# RetailIQ Data Dictionary (Baseline)

| Table | Purpose |
| --- | --- |
| users | Application accounts, role, activation, password hash, login timestamp |
| warehouses | Warehouse master data and capacity |
| suppliers | Supplier master data and lead time |
| categories | Product category master data |
| products | SKU-level inventory, pricing, stock thresholds, warehouse and supplier references |
| product_images | Product image references |
| inventory_movements | Stock movement ledger with type, quantity, reference, notes, actor, timestamp |
| sales_transactions | Imported sales records; this is preserved throughout the upgrade |
| purchase_orders / purchase_order_items | Existing purchasing headers and lines |
| sales_orders / sales_order_items | Existing sales order headers and lines |
| ml_runs | ML execution metadata, metrics JSON, artifact reference, actor and timestamp |

## Migration rules

- Additive schema changes only until explicit, verified data migrations exist.
- Existing SQLite data is never reset, recreated, or deleted by startup or deployment.
- Money will migrate from floating point to integer minor units/Decimal through backfilled columns and verified cutover migrations.
- New foreign keys and indexes are introduced only after data validation and documented migration checks.

## Phase 1 normalized additions

`organizations`, `roles`, `memberships`, `product_variants`, `stock_levels`, `returns`, `stock_counts`, `warehouse_transfers`, `batches`, `alerts`, `notifications`, `audit_logs`, `datasets`, `dataset_versions`, `model_versions`, `forecasts`, `forecast_actuals`, and `replenishment_recommendations` are additive tables. Existing products, sales, orders, movements, and ML runs remain in place.

`*_minor` columns store currency in integer minor units. Legacy floating price columns remain during the compatibility window and are backfilled at 100 minor units per major unit; new write paths will use the minor-unit columns before legacy floats are retired in a separately approved migration.
