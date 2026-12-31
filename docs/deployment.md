# Deployment

## Local development

Use SQLite and a project-local database path. Run migrations/additive initialization before serving. Preserve `instance/inventory_ai.db`; take a verified backup before every schema migration.

## Production target

- Gunicorn behind HTTPS reverse proxy
- PostgreSQL configured by `DATABASE_URL`
- Redis plus worker queue for imports, training, forecasts and large reports
- Persistent object storage for imports, reports, datasets and model artifacts
- `DEBUG=False`, environment-only secrets, secure cookies and managed backups

No production deployment may run a database recreate command. Alembic migrations must be applied against a backup and verified with row-count/integrity checks.

## Phase 1 migration procedure

1. Take a managed PostgreSQL snapshot (or rely on the automatic checksum-verified SQLite backup in local development).
2. Set `DATABASE_URL` to PostgreSQL in production or leave it unset for SQLite development.
3. Run `alembic upgrade head` once; do not run `create_all`, `drop_all`, or `downgrade`.
4. Verify legacy table counts, especially `sales_transactions`, and inspect `alembic_version`.
5. Deploy the application only after database checks pass.
