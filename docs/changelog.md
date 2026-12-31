# Changelog and Upgrade Plan

## 0.1.0 — Phase 0 baseline (2026-08-13)

- Created a verified pre-upgrade SQLite backup and application-state archive.
- Documented current architecture, data model, ML limitations, deployment plan, API surface and security plan.
- Added unauthenticated `/health` and `/readiness` endpoints.
- Added health/readiness test coverage.

## Next phases

| Phase | Files expected to change | Migration/risk | Compatibility |
| --- | --- | --- | --- |
| 1: database abstraction | config, persistence package, Alembic migrations, tests | additive/backfilled database migrations | SQLite retained for local development |
| 2: security/RBAC | config, auth/permission services, routes, templates, tests | role backfill and route enforcement | existing manager role mapped safely |
| 3–5: operations | database migrations, inventory/procurement services, templates | immutable ledger and workflow validation | preserve existing products and movements |
| 6–10: forecasting/optimization | forecasting services, models, migrations, tests | replace invalid validation; no metric manipulation | preserve historical ML runs as legacy records |
| 11–26: SaaS operations | UI, jobs, reports, observability, deployment | staged migrations and integration testing | versioned interfaces and rollback plans |

Every phase requires a backup, migration status, test result, changed-file list and limitations report before advancing.

## 0.2.0 — Phase 1 foundation (2026-08-13)

- Added SQLAlchemy engine/session abstraction with SQLite URL fallback and `DATABASE_URL` production configuration.
- Added Alembic configuration, automated SQLite migration backup, and the non-destructive normalized schema migration.
- Added organization/membership/role, stock, traceability, alerting, dataset, model registry, forecast, actuals, and replenishment tables.
- Added foreign-key relationships, requested operational indexes, and integer-minor-unit compatibility columns/backfill.
- The existing sqlite3 Flask query layer remains unchanged during this compatibility phase; converting each route/service to SQLAlchemy sessions is the next controlled transition before PostgreSQL application traffic is enabled.
