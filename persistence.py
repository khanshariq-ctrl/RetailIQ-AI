"""SQLAlchemy engine/session access used by Alembic and new domain services.

The legacy Flask query layer remains on sqlite3 during the staged migration. New
services must use this module so local SQLite and production PostgreSQL have the
same URL-driven configuration surface.
"""

from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Base(DeclarativeBase):
    pass


def database_url(database_path: str, configured_url: str | None = None) -> str:
    """Return an SQLAlchemy URL without creating or resetting a database."""
    if configured_url:
        return configured_url
    return f"sqlite:///{Path(database_path).resolve().as_posix()}"


def make_engine(database_path: str, configured_url: str | None = None) -> Engine:
    engine = create_engine(database_url(database_path, configured_url), pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys = ON")
    return engine


def make_session_factory(database_path: str, configured_url: str | None = None):
    return sessionmaker(bind=make_engine(database_path, configured_url), expire_on_commit=False)
