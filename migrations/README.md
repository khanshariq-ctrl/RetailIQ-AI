# RetailIQ Alembic Migrations

## Safety contract

Run migrations only against a verified backup. The Alembic environment automatically copies SQLite databases to `backups/pre-alembic-*` and verifies the copy checksum before opening the migration transaction. PostgreSQL must use a managed snapshot/backup before deployment.

Migrations are additive. Do not use `alembic downgrade` for Phase 1; restore the backup if a rollback is required.

## Development (SQLite)

```powershell
$env:DATABASE_URL = "sqlite:///C:/absolute/path/to/instance/inventory_ai.db"
alembic upgrade head
```

## Production (PostgreSQL)

```bash
export DATABASE_URL='postgresql+psycopg://user:password@host:5432/retailiq'
alembic upgrade head
```

Never run `drop_all`, `create_all`, a database recreation command, or an Alembic downgrade in deployment.
