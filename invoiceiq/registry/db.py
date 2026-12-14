"""Initialize and migrate SQLite, with explicit transaction and backup boundaries."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from os import environ
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool, StaticPool

from invoiceiq.core.config import DEMO_DIR

ROOT = Path(__file__).resolve().parents[2]


class RegistryError(ValueError):
    """Safe registry message for presentation at a transaction boundary."""


def configured_path() -> Path:
    """Resolve the deployment-controlled local database path."""
    path = Path(
        environ.get("INVOICEIQ_DB_PATH") or ROOT / "private" / "invoiceiq.sqlite3"
    ).resolve()
    if path == DEMO_DIR.resolve() or DEMO_DIR.resolve() in path.parents:
        raise RegistryError("Choose a database path outside the committed demo data.")
    return path


def _decimal_compare(left: str, right: str) -> int:
    a, b = Decimal(left), Decimal(right)
    return (a > b) - (a < b)


def make_engine(path: Path | None) -> Engine:
    """Create an engine for a private file or a dedicated in-memory connection."""
    url = URL.create("sqlite+pysqlite", database=str(path) if path else ":memory:")
    engine = create_engine(
        url,
        poolclass=NullPool if path else StaticPool,
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    @event.listens_for(engine, "connect")
    def configure(connection, _):
        connection.execute("PRAGMA foreign_keys = ON")
        connection.create_collation("decimal_value", _decimal_compare)

    return engine


class Database:
    """Own an engine and issue short-lived, exception-safe SQLAlchemy sessions."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path.resolve() if path else None
        self._lock = RLock()
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = make_engine(self.path)
        try:
            with self.engine.begin() as connection:
                # SQLite otherwise leaves DDL outside pysqlite's deferred transaction.
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                tables = set(inspect(connection).get_table_names())
                if tables and "alembic_version" not in tables:
                    raise RegistryError(
                        "This file contains an unmanaged database. Choose a dedicated InvoiceIQ path."
                    )
                config = Config(str(ROOT / "alembic.ini"))
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        except RegistryError:
            self.engine.dispose()
            raise
        except Exception as exc:
            self.engine.dispose()
            raise RegistryError(
                "The invoice database could not be opened or migrated."
            ) from exc

    @contextmanager
    def session(self, *, write: bool = False) -> Iterator[Session]:
        """Commit writes atomically and always close the SQLAlchemy session."""
        with self._lock, Session(self.engine, expire_on_commit=False) as session:
            try:
                if write:
                    session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                yield session
                if write:
                    session.commit()
            except SQLAlchemyError as exc:
                session.rollback()
                raise RegistryError(
                    "The database operation failed. Changes were rolled back."
                ) from exc

    def close(self) -> None:
        """Release engine resources."""
        self.engine.dispose()

    def backup(self) -> bytes:
        """Create a consistent SQLite online backup for the explicitly local workspace."""
        if self.path is None:
            raise RegistryError(
                "Database backups are available only in local persistent mode."
            )
        with TemporaryDirectory(prefix="invoiceiq-backup-") as folder:
            target = Path(folder) / "backup.sqlite3"
            try:
                with self.engine.connect() as connection:
                    destination = sqlite3.connect(target)
                    try:
                        connection.connection.driver_connection.backup(destination)
                    finally:
                        destination.close()
                return target.read_bytes()
            except (OSError, sqlite3.Error, SQLAlchemyError) as exc:
                raise RegistryError("SQLite could not produce the backup.") from exc
