"""Create a verified SQLite copy before Alembic upgrades; PostgreSQL relies on managed backups."""

import hashlib
import shutil
from datetime import datetime, timezone
from pathlib import Path


def backup_sqlite_database(database_url: str, project_root: Path) -> Path | None:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return None
    source = Path(database_url.removeprefix(prefix))
    if not source.exists():
        return None
    destination = project_root / "backups" / f"pre-alembic-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{source.name}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    if hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256(destination.read_bytes()).digest():
        destination.unlink(missing_ok=True)
        raise RuntimeError("SQLite backup checksum mismatch; migration was not started.")
    return destination
