# RetailIQ Architecture

## Current state

RetailIQ is a server-rendered Flask application with Jinja templates, Bootstrap/Chart.js assets, SQLite persistence, Flask-Login authentication, and service modules for imports, analytics, forecasting, advanced ML, and reports.

```text
Browser -> Flask routes -> services -> SQLite / model artifacts
                    -> Jinja templates + static CSS/JS
```

## Target architecture

```text
Browser -> reverse proxy -> Gunicorn/Flask -> PostgreSQL
                                      |-> Redis/background workers
                                      |-> object storage
```

The migration will be additive and backward-compatible where practical: SQLite remains the local-development default; PostgreSQL becomes the production target through SQLAlchemy and Alembic. No deployment step may recreate a database.

## Upgrade sequence

1. Baseline, safety, health checks, and documentation.
2. Database abstraction and additive migrations.
3. Security and server-side RBAC.
4. Immutable stock ledger and operational workflows.
5. Time-series forecasting, monitoring, and replenishment decisioning.
6. Background jobs, observability, and production deployment.
