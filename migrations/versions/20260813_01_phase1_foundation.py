"""Phase 1 normalized, additive inventory intelligence schema.

This revision upgrades the legacy RetailIQ schema in place. It does not drop,
rename, recreate, or truncate existing data tables. Alembic's environment takes
a checksum-verified SQLite copy before this upgrade starts.
"""

from alembic import op
import sqlalchemy as sa


revision = "20260813_01"
down_revision = "20260813_00"
branch_labels = None
depends_on = None


def _timestamps():
    return (sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))


def upgrade():
    op.create_table("organizations", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("name", sa.String(160), nullable=False, unique=True), sa.Column("slug", sa.String(80), nullable=False, unique=True), sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()), *_timestamps())
    op.create_table("roles", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("name", sa.String(40), nullable=False, unique=True), sa.Column("description", sa.String(255), nullable=True), sa.Column("permissions_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("memberships", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False), sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False), sa.Column("role_id", sa.Integer(), sa.ForeignKey("roles.id"), nullable=False), sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.UniqueConstraint("organization_id", "user_id", name="uq_membership_org_user"))
    op.create_table("product_variants", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False), sa.Column("sku", sa.String(100), nullable=False, unique=True), sa.Column("barcode", sa.String(100), nullable=True, unique=True), sa.Column("pack_size", sa.String(80), nullable=True), sa.Column("unit", sa.String(24), nullable=True), sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()), *_timestamps())
    op.create_table("stock_levels", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False), sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False), sa.Column("on_hand", sa.Integer(), nullable=False, server_default="0"), sa.Column("reserved", sa.Integer(), nullable=False, server_default="0"), sa.Column("damaged", sa.Integer(), nullable=False, server_default="0"), sa.Column("expired", sa.Integer(), nullable=False, server_default="0"), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False), sa.UniqueConstraint("product_id", "warehouse_id", name="uq_stock_level_product_warehouse"))
    op.create_table("returns", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("sales_transaction_id", sa.Integer(), sa.ForeignKey("sales_transactions.id"), nullable=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False), sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=True), sa.Column("quantity", sa.Integer(), nullable=False), sa.Column("reason", sa.String(255), nullable=True), sa.Column("returned_at", sa.DateTime(timezone=True), nullable=False), sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True))
    op.create_table("stock_counts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False), sa.Column("status", sa.String(32), nullable=False, server_default="draft"), sa.Column("counted_at", sa.DateTime(timezone=True), nullable=True), sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True), *_timestamps())
    op.create_table("warehouse_transfers", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False), sa.Column("from_warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False), sa.Column("to_warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False), sa.Column("quantity", sa.Integer(), nullable=False), sa.Column("status", sa.String(32), nullable=False, server_default="draft"), sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True), *_timestamps())
    op.create_table("batches", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False), sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False), sa.Column("lot_number", sa.String(100), nullable=False), sa.Column("expiry_date", sa.Date(), nullable=True), sa.Column("quantity", sa.Integer(), nullable=False), sa.UniqueConstraint("product_id", "warehouse_id", "lot_number", name="uq_batch_product_warehouse_lot"), *_timestamps())
    op.create_table("alerts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True), sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=True), sa.Column("alert_type", sa.String(64), nullable=False), sa.Column("severity", sa.String(16), nullable=False), sa.Column("message", sa.Text(), nullable=False), sa.Column("status", sa.String(24), nullable=False, server_default="open"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table("notifications", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False), sa.Column("alert_id", sa.Integer(), sa.ForeignKey("alerts.id"), nullable=True), sa.Column("channel", sa.String(24), nullable=False, server_default="in_app"), sa.Column("message", sa.Text(), nullable=False), sa.Column("read_at", sa.DateTime(timezone=True), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("audit_logs", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=True), sa.Column("actor_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True), sa.Column("action", sa.String(120), nullable=False), sa.Column("entity_type", sa.String(80), nullable=False), sa.Column("entity_id", sa.String(80), nullable=True), sa.Column("before_json", sa.Text(), nullable=True), sa.Column("after_json", sa.Text(), nullable=True), sa.Column("request_id", sa.String(64), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("datasets", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=True), sa.Column("name", sa.String(160), nullable=False), sa.Column("source_type", sa.String(50), nullable=False), sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("dataset_versions", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("datasets.id"), nullable=False), sa.Column("version", sa.Integer(), nullable=False), sa.Column("row_count", sa.Integer(), nullable=False), sa.Column("rejected_count", sa.Integer(), nullable=False, server_default="0"), sa.Column("checksum", sa.String(128), nullable=True), sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.UniqueConstraint("dataset_id", "version", name="uq_dataset_version"))
    op.create_table("model_versions", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("ml_run_id", sa.Integer(), sa.ForeignKey("ml_runs.id"), nullable=True), sa.Column("dataset_version_id", sa.Integer(), sa.ForeignKey("dataset_versions.id"), nullable=True), sa.Column("name", sa.String(160), nullable=False), sa.Column("version", sa.String(64), nullable=False), sa.Column("algorithm", sa.String(80), nullable=False), sa.Column("status", sa.String(24), nullable=False, server_default="candidate"), sa.Column("features_json", sa.Text(), nullable=False, server_default="[]"), sa.Column("metrics_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("hyperparameters_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("artifact_path", sa.Text(), nullable=True), sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.UniqueConstraint("name", "version", name="uq_model_version"))
    op.create_table("forecasts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("model_version_id", sa.Integer(), sa.ForeignKey("model_versions.id"), nullable=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False), sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=True), sa.Column("forecast_date", sa.Date(), nullable=False), sa.Column("quantity", sa.Integer(), nullable=False), sa.Column("lower_bound", sa.Integer(), nullable=True), sa.Column("upper_bound", sa.Integer(), nullable=True), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("forecast_actuals", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("forecast_id", sa.Integer(), sa.ForeignKey("forecasts.id"), nullable=False), sa.Column("actual_quantity", sa.Integer(), nullable=False), sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False), sa.UniqueConstraint("forecast_id", name="uq_forecast_actual"))
    op.create_table("replenishment_recommendations", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("forecast_id", sa.Integer(), sa.ForeignKey("forecasts.id"), nullable=True), sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False), sa.Column("warehouse_id", sa.Integer(), sa.ForeignKey("warehouses.id"), nullable=False), sa.Column("recommended_quantity", sa.Integer(), nullable=False), sa.Column("reason", sa.Text(), nullable=False), sa.Column("status", sa.String(24), nullable=False, server_default="pending"), sa.Column("approved_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True), *_timestamps())

    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_users_organization", "organizations", ["organization_id"], ["id"])
    for table in ("warehouses", "suppliers", "categories", "products", "purchase_orders", "sales_orders", "sales_transactions", "ml_runs"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(f"fk_{table}_organization", "organizations", ["organization_id"], ["id"])
    with op.batch_alter_table("products") as batch:
        batch.add_column(sa.Column("purchase_price_minor", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("selling_price_minor", sa.BigInteger(), nullable=True))
    with op.batch_alter_table("purchase_order_items") as batch:
        batch.add_column(sa.Column("unit_cost_minor", sa.BigInteger(), nullable=True))
    with op.batch_alter_table("sales_order_items") as batch:
        batch.add_column(sa.Column("unit_price_minor", sa.BigInteger(), nullable=True))
    with op.batch_alter_table("sales_transactions") as batch:
        batch.add_column(sa.Column("warehouse_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_sales_transactions_warehouse", "warehouses", ["warehouse_id"], ["id"])
        batch.add_column(sa.Column("unit_price_minor", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("purchase_price_minor", sa.BigInteger(), nullable=True))

    op.execute("INSERT INTO organizations (id, name, slug, is_active, created_at) VALUES (1, 'Default Organization', 'default', 1, CURRENT_TIMESTAMP)")
    op.execute("UPDATE users SET organization_id = 1 WHERE organization_id IS NULL")
    for table in ("warehouses", "suppliers", "categories", "products", "purchase_orders", "sales_orders", "sales_transactions", "ml_runs"):
        op.execute(f"UPDATE {table} SET organization_id = 1 WHERE organization_id IS NULL")
    op.execute("UPDATE products SET purchase_price_minor = CAST(ROUND(purchase_price * 100) AS BIGINT), selling_price_minor = CAST(ROUND(selling_price * 100) AS BIGINT) WHERE purchase_price_minor IS NULL")
    op.execute("UPDATE purchase_order_items SET unit_cost_minor = CAST(ROUND(unit_cost * 100) AS BIGINT) WHERE unit_cost_minor IS NULL")
    op.execute("UPDATE sales_order_items SET unit_price_minor = CAST(ROUND(unit_price * 100) AS BIGINT) WHERE unit_price_minor IS NULL")
    op.execute("UPDATE sales_transactions SET unit_price_minor = CAST(ROUND(unit_price * 100) AS BIGINT), purchase_price_minor = CAST(ROUND(purchase_price * 100) AS BIGINT) WHERE unit_price_minor IS NULL OR purchase_price_minor IS NULL")
    op.execute("INSERT INTO roles (id, name, description, permissions_json, created_at) VALUES (1, 'admin', 'Legacy administrator', '{}', CURRENT_TIMESTAMP), (2, 'manager', 'Legacy manager', '{}', CURRENT_TIMESTAMP), (3, 'analyst', 'Legacy analyst', '{}', CURRENT_TIMESTAMP), (4, 'warehouse_operator', 'Warehouse operator', '{}', CURRENT_TIMESTAMP)")
    op.execute("INSERT INTO memberships (organization_id, user_id, role_id, is_active, created_at) SELECT 1, id, CASE role WHEN 'admin' THEN 1 WHEN 'analyst' THEN 3 ELSE 2 END, is_active, CURRENT_TIMESTAMP FROM users")

    op.create_index("ix_products_sku", "products", ["sku"])
    op.create_index("ix_products_supplier", "products", ["supplier_id"])
    op.create_index("ix_sales_invoice", "sales_transactions", ["invoice"])
    op.create_index("ix_sales_warehouse_date", "sales_transactions", ["warehouse_id", "transaction_date"])
    op.create_index("ix_forecasts_product_date", "forecasts", ["product_id", "warehouse_id", "forecast_date"])
    op.create_index("ix_forecasts_date", "forecasts", ["forecast_date"])
    op.create_index("ix_ml_runs_created_at", "ml_runs", ["created_at"])
    op.create_index("ix_stock_levels_warehouse", "stock_levels", ["warehouse_id"])
    op.create_index("ix_alerts_status", "alerts", ["status", "severity"])


def downgrade():
    raise RuntimeError("Phase 1 is intentionally non-destructive. Restore the verified pre-migration backup instead of downgrading.")
