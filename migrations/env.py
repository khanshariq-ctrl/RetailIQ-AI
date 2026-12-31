from logging.config import fileConfig
import os
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

from persistence import Base, database_url
from scripts.pre_migration_backup import backup_sqlite_database

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)

project_root = Path(__file__).resolve().parents[1]
url = os.getenv("DATABASE_URL") or database_url(str(project_root / "instance" / "inventory_ai.db"))
config.set_main_option("sqlalchemy.url", url)
target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    backup_sqlite_database(url, project_root)
    connectable = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
