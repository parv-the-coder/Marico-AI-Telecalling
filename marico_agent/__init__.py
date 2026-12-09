"""Marico AI telecalling agent: data, business logic and order engine."""
from .catalog import Catalog
from .data import Store, build_database
from .order import CallSession
from .recommender import call_brief, call_plan


def open_store(db_path=None) -> tuple[Store, Catalog]:
    from . import config
    store = Store(db_path or config.DB_PATH)
    return store, Catalog(store.products)


__all__ = ["Catalog", "Store", "CallSession", "build_database", "call_brief",
           "call_plan", "open_store"]
