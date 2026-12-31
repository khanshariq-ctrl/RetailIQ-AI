"""Add warehouse master-data fields and warehouse-scoped movement ledger."""
from alembic import op
import sqlalchemy as sa

revision = "20260813_02"
down_revision = "20260813_01"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("warehouses") as batch:
        batch.add_column(sa.Column("code", sa.String(40), nullable=True))
        batch.add_column(sa.Column("city", sa.String(100), nullable=False, server_default=""))
        batch.add_column(sa.Column("state", sa.String(100), nullable=False, server_default=""))
        batch.add_column(sa.Column("pincode", sa.String(20), nullable=False, server_default=""))
        batch.add_column(sa.Column("contact_number", sa.String(30), nullable=False, server_default=""))
        batch.add_column(sa.Column("capacity_unit", sa.String(24), nullable=False, server_default="units"))
    op.execute("UPDATE warehouses SET code = 'WH-' || id WHERE code IS NULL OR code = ''")
    op.create_index("ix_warehouses_code", "warehouses", ["code"], unique=True)
    with op.batch_alter_table("inventory_movements") as batch:
        batch.add_column(sa.Column("warehouse_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_inventory_movements_warehouse", "warehouses", ["warehouse_id"], ["id"])
    op.execute("UPDATE inventory_movements SET warehouse_id=(SELECT warehouse_id FROM products WHERE products.id=inventory_movements.product_id) WHERE warehouse_id IS NULL")


def downgrade():
    raise RuntimeError("Warehouse migration is additive; restore the pre-migration backup to roll back.")
