"""Command line: python -m marico_agent.cli {build-db|brief RID|plan|quality}"""
from __future__ import annotations

import argparse
import json

import pandas as pd

from . import build_database, call_brief, call_plan, open_store
from .quality import report


def main() -> None:
    ap = argparse.ArgumentParser(prog="marico_agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build-db", help="(re)load the Excel workbook into SQLite")
    b = sub.add_parser("brief", help="show the pre-call brief for a retailer")
    b.add_argument("retailer_id")
    p = sub.add_parser("plan", help="today's prioritised call list")
    p.add_argument("--top", type=int, default=20)
    sub.add_parser("quality", help="data-quality findings")
    a = ap.parse_args()

    if a.cmd == "build-db":
        # A clean slate for a demo: live calls, the mock distributor's orders, transcripts.
        from . import config
        removed = []
        dms = config.DATA_DIR / "dms.db"
        if dms.exists():
            dms.unlink()
            removed.append("mock distributor orders (dms.db)")
        old = list((config.DATA_DIR / "transcripts").glob("*.json"))
        for f in old:
            f.unlink()
        if old:
            removed.append(f"{len(old)} transcripts")
        print("Built", build_database())
        if removed:
            print("Cleared", ", ".join(removed))
        return
    store, catalog = open_store()
    if a.cmd == "brief":
        print(json.dumps(call_brief(store, catalog, a.retailer_id.upper()),
                         indent=2, ensure_ascii=False, default=str))
    elif a.cmd == "plan":
        df = call_plan(store, catalog)
        with pd.option_context("display.width", 200, "display.max_columns", 20):
            print(df.head(a.top).to_string(index=False))
            print(f"\n{int(df.call.sum())} of {len(df)} retailers to call; "
                  f"{int((df.reason == 'Do-not-call flag').sum())} do-not-call.")
    elif a.cmd == "quality":
        for f in report(store):
            print(f"- [{f['count']}] {f['issue']}\n    -> {f['handling']}")


if __name__ == "__main__":
    main()
