import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app, g
from werkzeug.security import generate_password_hash


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL CHECK(length(full_name) BETWEEN 2 AND 120),
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'manager' CHECK(role IN ('admin', 'manager', 'analyst')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS warehouses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    location TEXT NOT NULL,
    capacity_units INTEGER NOT NULL CHECK(capacity_units > 0),
    address TEXT NOT NULL DEFAULT '',
    manager_name TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT,
    phone TEXT,
    gst_number TEXT NOT NULL DEFAULT '',
    contact_name TEXT NOT NULL DEFAULT '',
    lead_time_days INTEGER NOT NULL DEFAULT 7 CHECK(lead_time_days >= 0),
    rating REAL CHECK(rating IS NULL OR (rating >= 1 AND rating <= 5)),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    category_id INTEGER REFERENCES categories(id),
    description TEXT NOT NULL DEFAULT '',
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    supplier_id INTEGER REFERENCES suppliers(id),
    purchase_price REAL NOT NULL CHECK(purchase_price >= 0),
    selling_price REAL NOT NULL CHECK(selling_price >= 0),
    current_stock INTEGER NOT NULL DEFAULT 0 CHECK(current_stock >= 0),
    reorder_level INTEGER NOT NULL DEFAULT 0 CHECK(reorder_level >= 0),
    safety_stock INTEGER NOT NULL DEFAULT 0 CHECK(safety_stock >= 0),
    expiry_date TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS product_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    storage_name TEXT NOT NULL UNIQUE,
    original_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0,1)),
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    po_number TEXT NOT NULL UNIQUE,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','approved','received','cancelled')),
    expected_date TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS purchase_order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_order_id INTEGER NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    unit_cost REAL NOT NULL CHECK(unit_cost >= 0)
);

CREATE TABLE IF NOT EXISTS sales_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT NOT NULL UNIQUE,
    customer_name TEXT NOT NULL,
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','confirmed','fulfilled','cancelled')),
    order_date TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS sales_order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sales_order_id INTEGER NOT NULL REFERENCES sales_orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    unit_price REAL NOT NULL CHECK(unit_price >= 0)
);

CREATE TABLE IF NOT EXISTS inventory_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    warehouse_id INTEGER REFERENCES warehouses(id),
    movement_type TEXT NOT NULL CHECK(movement_type IN ('opening', 'receipt', 'sale', 'adjustment')),
    quantity INTEGER NOT NULL,
    reference TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS sales_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_date TEXT NOT NULL,
    invoice TEXT NOT NULL,
    product_id INTEGER REFERENCES products(id),
    product_sku TEXT NOT NULL,
    product_name TEXT NOT NULL,
    category TEXT NOT NULL,
    warehouse TEXT NOT NULL,
    supplier TEXT,
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    unit_price REAL NOT NULL CHECK(unit_price >= 0),
    purchase_price REAL NOT NULL CHECK(purchase_price >= 0),
    discount REAL NOT NULL DEFAULT 0 CHECK(discount >= 0 AND discount <= 1),
    promotion INTEGER NOT NULL DEFAULT 0 CHECK(promotion IN (0,1)),
    weather TEXT,
    is_holiday INTEGER NOT NULL DEFAULT 0 CHECK(is_holiday IN (0,1)),
    festival TEXT,
    region TEXT,
    customer_rating REAL,
    returned_quantity INTEGER NOT NULL DEFAULT 0 CHECK(returned_quantity >= 0),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ml_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_type TEXT NOT NULL CHECK(run_type IN ('forecast','classification','segmentation','association','q_learning')),
    model_name TEXT NOT NULL,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    artifact_path TEXT,
    created_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS stock_levels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id),
    warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    on_hand INTEGER NOT NULL DEFAULT 0 CHECK(on_hand >= 0),
    reserved INTEGER NOT NULL DEFAULT 0 CHECK(reserved >= 0),
    damaged INTEGER NOT NULL DEFAULT 0 CHECK(damaged >= 0),
    expired INTEGER NOT NULL DEFAULT 0 CHECK(expired >= 0),
    updated_at TEXT NOT NULL,
    UNIQUE(product_id, warehouse_id)
);

CREATE TABLE IF NOT EXISTS warehouse_transfers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id),
    from_warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    to_warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','approved','in_transit','received','completed','cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    completed_by INTEGER REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS copilot_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
    content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 4000),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_copilot_messages_user_date
    ON copilot_messages(user_id, created_at, id);

CREATE INDEX IF NOT EXISTS idx_products_warehouse ON products(warehouse_id);
CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);
CREATE INDEX IF NOT EXISTS idx_products_reorder ON products(current_stock, reorder_level);
CREATE INDEX IF NOT EXISTS idx_movements_product_date ON inventory_movements(product_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_sales_date ON sales_transactions(transaction_date);
CREATE INDEX IF NOT EXISTS idx_sales_product_date ON sales_transactions(product_sku, transaction_date);
CREATE INDEX IF NOT EXISTS idx_ml_runs_type_date ON ml_runs(run_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_purchase_orders_supplier_status ON purchase_orders(supplier_id, status);
CREATE INDEX IF NOT EXISTS idx_sales_orders_warehouse_status ON sales_orders(warehouse_id, status);
CREATE INDEX IF NOT EXISTS idx_stock_levels_warehouse ON stock_levels(warehouse_id, product_id);
CREATE INDEX IF NOT EXISTS idx_transfers_status ON warehouse_transfers(status, from_warehouse_id, to_warehouse_id);
"""


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db():
    if "db" not in g:
        path = Path(current_app.config["DATABASE"])
        path.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(path)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app):
    with app.app_context():
        db = get_db()
        db.executescript(SCHEMA)
        _migrate_schema(db)
        _ensure_operational_defaults(db)
        db.execute("CREATE INDEX IF NOT EXISTS idx_products_category_id ON products(category_id)")
        db.commit()
        _create_bootstrap_admin(app, db)


def _create_bootstrap_admin(app, db):
    email = app.config.get("ADMIN_EMAIL")
    password = app.config.get("ADMIN_PASSWORD")
    if not email or not password:
        return
    exists = db.execute("SELECT id FROM users WHERE email = ?", (email.strip(),)).fetchone()
    if not exists:
        db.execute(
            "INSERT INTO users (full_name,email,password_hash,role,created_at) VALUES (?,?,?,?,?)",
            ("Platform Administrator", email.strip().lower(), generate_password_hash(password), "admin", utcnow()),
        )
        db.commit()


def _ensure_operational_defaults(db):
    warehouses = [
        ("Gurugram Warehouse", "WH-GUR", "Gurugram, Haryana"),
        ("Ghaziabad Warehouse", "WH-GHA", "Ghaziabad, Uttar Pradesh"),
        ("Faridabad Warehouse", "WH-FAR", "Faridabad, Haryana"),
        ("Delhi Central Warehouse", "WH-DEL", "Delhi, India"),
        ("Noida Warehouse", "WH-NOI", "Noida, Uttar Pradesh"),
    ]

    for name, code, location in warehouses:
        existing = db.execute(
            "SELECT id FROM warehouses WHERE lower(name) = lower(?)",
            (name,)
        ).fetchone()

        if existing:
            db.execute(
                """
                UPDATE warehouses
                SET code = ?, location = ?, is_active = 1
                WHERE id = ?
                """,
                (code, location, existing["id"])
            )
        else:
            db.execute(
                """
                INSERT INTO warehouses
                (name, code, location, capacity_units, capacity_unit, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (name, code, location, 100000, "units", 1, utcnow())
            )

    # Keep the existing warehouse for now because current products
    # are still linked to it. We will remap them in the next step.
    if not db.execute(
        "SELECT 1 FROM warehouses WHERE lower(name) = lower(?)",
        ("Primary Warehouse",)
    ).fetchone():
        db.execute(
            """
            INSERT INTO warehouses
            (name, code, location, capacity_units, capacity_unit, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "Primary Warehouse",
                "WH-PRIMARY",
                "Main operations facility",
                100000,
                "units",
                1,
                utcnow()
            )
        )

    if not db.execute("SELECT 1 FROM suppliers LIMIT 1").fetchone():
        db.execute(
            """
            INSERT INTO suppliers
            (name, lead_time_days, created_at)
            VALUES (?, ?, ?)
            """,
            ("Unassigned supplier", 0, utcnow())
        )

def _migrate_schema(db):
    """Applies additive SQLite upgrades for databases created before Phase 0."""
    columns = {row["name"] for row in db.execute("PRAGMA table_info(warehouses)")}
    if "address" not in columns:
        db.execute("ALTER TABLE warehouses ADD COLUMN address TEXT NOT NULL DEFAULT ''")
    if "manager_name" not in columns:
        db.execute("ALTER TABLE warehouses ADD COLUMN manager_name TEXT NOT NULL DEFAULT ''")
    for name, definition in (("code", "TEXT"), ("city", "TEXT NOT NULL DEFAULT ''"), ("state", "TEXT NOT NULL DEFAULT ''"), ("pincode", "TEXT NOT NULL DEFAULT ''"), ("contact_number", "TEXT NOT NULL DEFAULT ''"), ("capacity_unit", "TEXT NOT NULL DEFAULT 'units'")):
        if name not in columns:
            db.execute(f"ALTER TABLE warehouses ADD COLUMN {name} {definition}")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(suppliers)")}
    if "gst_number" not in columns:
        db.execute("ALTER TABLE suppliers ADD COLUMN gst_number TEXT NOT NULL DEFAULT ''")
    if "contact_name" not in columns:
        db.execute("ALTER TABLE suppliers ADD COLUMN contact_name TEXT NOT NULL DEFAULT ''")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(products)")}
    if "category_id" not in columns:
        db.execute("ALTER TABLE products ADD COLUMN category_id INTEGER REFERENCES categories(id)")
    db.execute("UPDATE warehouses SET code = 'WH-' || id WHERE code IS NULL OR code = ''")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_warehouses_code ON warehouses(code)")
    movement_columns = {row["name"] for row in db.execute("PRAGMA table_info(inventory_movements)")}
    if "warehouse_id" not in movement_columns:
        db.execute("ALTER TABLE inventory_movements ADD COLUMN warehouse_id INTEGER REFERENCES warehouses(id)")
    db.execute("UPDATE inventory_movements SET warehouse_id = (SELECT warehouse_id FROM products WHERE products.id = inventory_movements.product_id) WHERE warehouse_id IS NULL")
    sales_columns = {row["name"] for row in db.execute("PRAGMA table_info(sales_transactions)")}
    if "warehouse_id" not in sales_columns:
        db.execute("ALTER TABLE sales_transactions ADD COLUMN warehouse_id INTEGER REFERENCES warehouses(id)")
    db.execute("UPDATE sales_transactions SET warehouse_id=(SELECT id FROM warehouses WHERE lower(warehouses.name)=lower(sales_transactions.warehouse) OR lower(warehouses.code)=lower(sales_transactions.warehouse) LIMIT 1) WHERE warehouse_id IS NULL")
    db.execute("CREATE INDEX IF NOT EXISTS idx_sales_warehouse_date ON sales_transactions(warehouse_id, transaction_date)")
    movement_sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='inventory_movements'").fetchone()["sql"]
    if "transfer_out" not in movement_sql:
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute("""CREATE TABLE inventory_movements_phase1 (
            id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            warehouse_id INTEGER REFERENCES warehouses(id), movement_type TEXT NOT NULL CHECK(movement_type IN ('opening','receipt','sale','adjustment','transfer_out','transfer_in')),
            quantity INTEGER NOT NULL, reference TEXT, notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, created_by INTEGER REFERENCES users(id))""")
        db.execute("INSERT INTO inventory_movements_phase1 (id,product_id,warehouse_id,movement_type,quantity,reference,notes,created_at,created_by) SELECT id,product_id,warehouse_id,movement_type,quantity,reference,notes,created_at,created_by FROM inventory_movements")
        db.execute("DROP TABLE inventory_movements")
        db.execute("ALTER TABLE inventory_movements_phase1 RENAME TO inventory_movements")
        db.execute("CREATE INDEX IF NOT EXISTS idx_movements_product_date ON inventory_movements(product_id, created_at DESC)")
        db.execute("PRAGMA foreign_keys = ON")
    db.execute("INSERT OR IGNORE INTO stock_levels (product_id,warehouse_id,on_hand,updated_at) SELECT id,warehouse_id,current_stock,? FROM products", (utcnow(),))
    transfer_columns = {row["name"] for row in db.execute("PRAGMA table_info(warehouse_transfers)")}
    for name, definition in (
        ("approved_at", "TEXT"), ("approved_by", "INTEGER REFERENCES users(id)"),
        ("dispatched_at", "TEXT"), ("dispatched_by", "INTEGER REFERENCES users(id)"),
        ("received_at", "TEXT"), ("received_by", "INTEGER REFERENCES users(id)"),
        ("dispatched_quantity", "INTEGER NOT NULL DEFAULT 0"),
        ("received_quantity", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in transfer_columns:
            db.execute(f"ALTER TABLE warehouse_transfers ADD COLUMN {name} {definition}")
