"""Data layer: loads the synthetic workbook into SQLite and serves lookups.

Reference data (retailers, products, history, inventory, preferences) is read
from the workbook. Operational data the agent creates (orders, tasks, call
logs) is written to the same database, standing in for the distributor's
order-management system and Marico's CRM.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import config

SHEETS = {
    "Retailer_Master": "retailers",
    "Product_Master": "products",
    "Purchase_History": "purchase_history",
    "Distributor_Inventory": "inventory",
    "Retailer_Preferences": "preferences",
    "Call_Scenarios": "scenarios",
}

OPERATIONAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    call_id TEXT NOT NULL,
    retailer_id TEXT NOT NULL,
    distributor_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    language TEXT,
    total_units INTEGER NOT NULL,
    total_value_inr REAL NOT NULL,
    confirmation_status TEXT NOT NULL,
    channel TEXT NOT NULL,
    record_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS order_lines (
    order_id TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    sku_id TEXT NOT NULL,
    product_name TEXT NOT NULL,
    pack_size TEXT NOT NULL,
    quantity_units INTEGER NOT NULL,
    unit_price_inr REAL NOT NULL,
    line_value_inr REAL NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (order_id, line_no)
);
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    call_id TEXT NOT NULL,
    retailer_id TEXT NOT NULL,
    task_type TEXT NOT NULL,
    status TEXT NOT NULL,
    due_at TEXT,
    details TEXT NOT NULL,
    created_at TEXT NOT NULL
);
-- Outbox: an order is queued for the distributor's system in the same transaction
-- that saves it, so a distributor outage never loses an order or blocks a call.
CREATE TABLE IF NOT EXISTS order_sync (
    order_id TEXT PRIMARY KEY,
    distributor_id TEXT NOT NULL,
    status TEXT NOT NULL,              -- PENDING | RETRY | ACKED | REJECTED | FAILED | TEST_RUN
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    dms_ref TEXT,
    expected_delivery TEXT,
    last_error TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS call_log (
    call_id TEXT PRIMARY KEY,
    retailer_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    languages TEXT,
    outcome TEXT,
    order_id TEXT,
    summary_json TEXT
);
"""


def load_workbook(path: Path = config.EXCEL_PATH) -> dict[str, pd.DataFrame]:
    """Read every data sheet, trim strings and normalise obvious types."""
    raw = pd.read_excel(path, sheet_name=list(SHEETS))
    out: dict[str, pd.DataFrame] = {}
    for sheet, table in SHEETS.items():
        df = raw[sheet].copy()
        df.columns = [c.strip() for c in df.columns]
        for col in df.columns:
            if df[col].dtype == object or str(df[col].dtype).startswith("str"):
                df[col] = df[col].astype(str).str.strip()
        out[table] = df
    out["preferences"]["Do_Not_Call_Flag"] = (
        out["preferences"]["Do_Not_Call_Flag"].str.lower().eq("yes")
    )
    return out


def build_database(db_path: Path = config.DB_PATH,
                   excel_path: Path = config.EXCEL_PATH) -> Path:
    """(Re)create the SQLite database from the workbook. Wipes operational data."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    frames = load_workbook(excel_path)
    with sqlite3.connect(db_path) as con:
        for table, df in frames.items():
            df.to_sql(table, con, index=False)
        con.executescript(OPERATIONAL_SCHEMA)
        con.execute("CREATE UNIQUE INDEX ix_inv ON inventory(Distributor_ID, SKU_ID)")
        con.execute("CREATE INDEX ix_hist ON purchase_history(Retailer_ID)")
    return db_path


@dataclass(frozen=True)
class Product:
    sku_id: str
    brand: str
    name: str
    pack_size: str
    category: str
    mrp: float
    price: float          # distributor billing price, used for order value
    selling_unit: str
    moq: int

    @property
    def label(self) -> str:
        return f"{self.name} {self.pack_size}"


class Store:
    """Thin repository over SQLite. Reference data is cached in memory."""

    def __init__(self, db_path: Path = config.DB_PATH):
        if not db_path.exists():
            build_database(db_path)
        self.db_path = db_path
        self.con = sqlite3.connect(db_path, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(OPERATIONAL_SCHEMA)
        self._load_reference()

    # ------------------------------------------------------------- caching
    def _load_reference(self) -> None:
        q = lambda sql: pd.read_sql_query(sql, self.con)  # noqa: E731
        self.retailers = q(
            "SELECT r.*, p.Preferred_Calling_Window, p.Preferred_Brands, "
            "p.Purchase_Frequency_Days, p.Typical_Order_Value_INR, "
            "p.Cross_Sell_Opportunity, p.Do_Not_Call_Flag "
            "FROM retailers r JOIN preferences p USING (Retailer_ID)"
        ).set_index("Retailer_ID", drop=False)
        self.retailers.index.name = None
        self.retailers["Do_Not_Call_Flag"] = self.retailers["Do_Not_Call_Flag"].astype(bool)
        self.history = q("SELECT * FROM purchase_history")
        prods = q("SELECT * FROM products")
        self.products: dict[str, Product] = {
            r.SKU_ID: Product(r.SKU_ID, r.Brand, r.Product_Name, r.Pack_Size,
                              r.Category, float(r.MRP_INR),
                              float(r.Distributor_Billing_Price_INR),
                              r.Selling_Unit, int(r.MOQ_Units))
            for r in prods.itertuples()
        }

    # ------------------------------------------------------------- lookups
    def retailer(self, retailer_id: str) -> dict:
        if retailer_id not in self.retailers.index:
            raise KeyError(f"Unknown retailer {retailer_id}")
        row = self.retailers.loc[retailer_id].to_dict()
        row["Preferred_Brands"] = [b.strip() for b in str(row["Preferred_Brands"]).split(",") if b.strip()]
        return row

    def product(self, sku_id: str) -> Product:
        if sku_id not in self.products:
            raise KeyError(f"Unknown SKU {sku_id}")
        return self.products[sku_id]

    def retailer_history(self, retailer_id: str) -> pd.DataFrame:
        return self.history[self.history.Retailer_ID == retailer_id].copy()

    def stock(self, distributor_id: str, sku_id: str) -> tuple[int, str]:
        row = self.con.execute(
            "SELECT Available_Stock_Units, Stock_Status FROM inventory "
            "WHERE Distributor_ID=? AND SKU_ID=?", (distributor_id, sku_id)).fetchone()
        if row is None:
            return 0, "Not listed"
        return int(row[0]), row[1]

    def distributor_stock(self, distributor_id: str) -> dict[str, int]:
        rows = self.con.execute(
            "SELECT SKU_ID, Available_Stock_Units FROM inventory WHERE Distributor_ID=?",
            (distributor_id,)).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    def open_tasks(self, retailer_id: str) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM tasks WHERE retailer_id=? AND status='OPEN' ORDER BY created_at",
            (retailer_id,)).fetchall()
        return [dict(r) for r in rows]

    # -------------------------------------------------------------- writes
    def deduct_stock(self, distributor_id: str, sku_id: str, qty: int) -> None:
        self.con.execute(
            "UPDATE inventory SET Available_Stock_Units = Available_Stock_Units - ?, "
            "Stock_Status = CASE WHEN Available_Stock_Units - ? <= 0 THEN 'Out of stock' "
            "WHEN Available_Stock_Units - ? <= 15 THEN 'Low stock' ELSE 'Available' END "
            "WHERE Distributor_ID=? AND SKU_ID=?",
            (qty, qty, qty, distributor_id, sku_id))

    def set_do_not_call(self, retailer_id: str) -> None:
        self.con.execute("UPDATE preferences SET Do_Not_Call_Flag=1 WHERE Retailer_ID=?",
                         (retailer_id,))
        self.retailers.loc[retailer_id, "Do_Not_Call_Flag"] = True

    def insert(self, table: str, row: dict) -> None:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        self.con.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(row.values()))

    def upsert_call(self, row: dict) -> None:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        self.con.execute(f"INSERT OR REPLACE INTO call_log ({cols}) VALUES ({marks})",
                         tuple(row.values()))

    def update_call_summary(self, call_id: str, **fields) -> None:
        """Merge fields (e.g. metrics) into a call's summary_json."""
        row = self.con.execute("SELECT summary_json FROM call_log WHERE call_id=?",
                               (call_id,)).fetchone()
        if row is None:
            return
        summary = json.loads(row[0]) if row[0] else {}
        summary.update(fields)
        self.con.execute("UPDATE call_log SET summary_json=? WHERE call_id=?",
                         (json.dumps(summary, ensure_ascii=False, default=str), call_id))

    def commit(self) -> None:
        self.con.commit()
