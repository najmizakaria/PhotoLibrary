"""SQLite catalog persistence, migrations, and repository utilities."""

from .connection import DatabaseManager
from .migrations import CURRENT_SCHEMA_VERSION, run_migrations
from .repository import CatalogRepository

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "CatalogRepository",
    "DatabaseManager",
    "run_migrations",
]
