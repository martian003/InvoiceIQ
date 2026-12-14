"""Apply SQLite schema revisions through the configured registry engine."""

from alembic import context
from sqlalchemy import inspect

from invoiceiq.registry.db import RegistryError, configured_path, make_engine
from invoiceiq.registry.models import Base, DecimalText


def render_type(kind, item, _):
    """Render fixed SQLite schema types independently of application imports."""
    return "sa.Text()" if kind == "type" and isinstance(item, DecimalText) else False


def migrate(connection) -> None:
    """Run migration operations against a supplied engine connection."""
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        render_as_batch=True,
        render_item=render_type,
    )
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    migrate(connection)
else:
    path = configured_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = make_engine(path)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            tables = set(inspect(connection).get_table_names())
            if tables and "alembic_version" not in tables:
                raise RegistryError(
                    "This file contains an unmanaged database. Choose a dedicated InvoiceIQ path."
                )
            migrate(connection)
    finally:
        engine.dispose()
