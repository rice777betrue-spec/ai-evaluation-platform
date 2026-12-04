from alembic import context
from app.core.db import build_engine, db_url
from app.models import Base

if context.is_offline_mode():
    context.configure(url=db_url(), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = build_engine()
    try:
        with engine.connect() as conn:
            # SQLite table copies require FK enforcement suspended on this migration
            # connection only. Explicit BEGIN makes DDL + copy + check atomic.
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            context.configure(connection=conn, target_metadata=Base.metadata)

            with context.begin_transaction():
                context.run_migrations()
            if conn.exec_driver_sql("PRAGMA foreign_key_check").first():
                raise RuntimeError("Migration introduced invalid foreign keys")
            conn.commit()
    finally:
        engine.dispose()
