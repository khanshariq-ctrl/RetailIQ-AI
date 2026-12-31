"""Idempotently seed synthetic PepsiCo/Bisleri inventory decision examples.

All sales rows are synthetic. Opening balances are recorded separately from
sales transactions, and existing product balances are never overwritten.
"""

from __future__ import annotations

import os
import random
import sys
from datetime import date, timedelta
from math import pi, sin
from pathlib import Path

from dotenv import load_dotenv


load_dotenv()
os.environ.setdefault(
    "SECRET_KEY",
    "retailiq-demo-seed-local-only-key-0000000000000000",
)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app  # noqa: E402
from database import get_db, utcnow  # noqa: E402


HISTORY_DAYS = 180
DEAD_STOCK_HISTORY_DAYS = 60
DEMO_MARKER = "RetailIQ synthetic demo; representative entry, not manufacturer verified."
OPENING_REFERENCE_PREFIX = "RETAILIQ-DEMO-OPEN-"

# stock, reorder level, safety stock, mean daily sales, purchase price, selling price
PRODUCTS = [
    ("PEP300CAN001", "Pepsi 300ml Can", "Carbonated Soft Drink", 10, 300, 140, 38, 12.5, 16.0),
    ("PEP2LPET002", "Pepsi 2L PET", "Carbonated Soft Drink", 450, 1000, 100, 16, 65.0, 85.0),
    ("MD500PET002", "Mountain Dew 500ml PET", "Carbonated Soft Drink", 1300, 900, 120, 10, 24.0, 32.0),
    ("MIR500PET002", "Mirinda Orange 500ml PET", "Carbonated Soft Drink", 300, 1000, 110, 9, 22.0, 29.0),
    ("7UP1LPET002", "7UP 1L PET", "Carbonated Soft Drink", 1300, 900, 150, 7, 42.0, 55.0),
    ("STG250PET002", "Sting Energy 250ml PET", "Energy Drink", 20, 250, 100, 30, 17.0, 22.0),
    ("AQU1LPET002", "Aquafina 1L Bottle", "Packaged Drinking Water", 1300, 900, 100, 8, 16.0, 22.0),
    ("BIS500PET002", "Bisleri 500ml Bottle", "Packaged Drinking Water", 550, 1000, 120, 18, 8.0, 12.0),
    ("BIS1LPET002", "Bisleri 1L Bottle", "Packaged Drinking Water", 1000, 300, 100, 6, 14.0, 19.0),
    ("BIS20LJAR002", "Bisleri 20L Water Jar", "Packaged Drinking Water", 1200, 900, 50, 5, 55.0, 75.0),
]


def _choose_sku(db, requested_sku: str, name: str) -> str:
    """Reuse this seed's SKU, otherwise pick an unused deterministic suffix."""
    existing_seed = db.execute(
        "SELECT sku, description FROM products WHERE name = ? COLLATE NOCASE",
        (name,),
    ).fetchall()
    for row in existing_seed:
        if DEMO_MARKER in (row["description"] or ""):
            return row["sku"]

    sku = requested_sku
    suffix = 1
    while db.execute(
        "SELECT 1 FROM products WHERE sku = ? COLLATE NOCASE", (sku,)
    ).fetchone():
        sku = f"{requested_sku}-D{suffix:02d}"
        suffix += 1
    return sku


def _sales_quantity(sku: str, target: int, day: date) -> int | None:
    rng = random.Random(f"{sku}:{day.isoformat()}")
    if rng.random() < 0.08:
        return None
    weekday_factor = 1.18 if day.weekday() in (4, 5) else 0.88 if day.weekday() == 0 else 1.0
    seasonal_factor = 1.0 + 0.12 * sin(day.timetuple().tm_yday * 2 * pi / 365)
    return max(1, round(target * weekday_factor * seasonal_factor * rng.uniform(0.78, 1.22)))


def seed() -> dict:
    app = create_app()
    with app.app_context():
        db = get_db()
        db.execute("BEGIN IMMEDIATE")
        try:
            warehouse = db.execute(
                "SELECT id, name FROM warehouses WHERE is_active = 1 ORDER BY id LIMIT 1"
            ).fetchone()
            if not warehouse:
                raise RuntimeError("RetailIQ has no active warehouse for demo inventory.")

            today = date.today()
            start = today - timedelta(days=HISTORY_DAYS - 1)
            now = utcnow()
            inserted_products = 0
            inserted_sales = 0
            substitutions = []
            seeded = []

            for requested_sku, name, category, stock, reorder, safety, mean_sales, buy, sell in PRODUCTS:
                sku = _choose_sku(db, requested_sku, name)
                if sku != requested_sku:
                    substitutions.append((requested_sku, sku))

                product = db.execute(
                    "SELECT * FROM products WHERE sku = ? COLLATE NOCASE", (sku,)
                ).fetchone()
                if product is None:
                    cursor = db.execute(
                        """
                        INSERT INTO products (
                            sku, name, category, description, warehouse_id,
                            supplier_id, purchase_price, selling_price,
                            current_stock, reorder_level, safety_stock,
                            is_active, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (sku, name, category, DEMO_MARKER, warehouse["id"], buy, sell,
                         stock, reorder, safety, now, now),
                    )
                    product_id = cursor.lastrowid
                    inserted_products += 1
                    db.execute(
                        """
                        INSERT INTO stock_levels (product_id, warehouse_id, on_hand, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (product_id, warehouse["id"], stock, now),
                    )
                    db.execute(
                        """
                        INSERT INTO inventory_movements (
                            product_id, warehouse_id, movement_type, quantity,
                            reference, notes, created_at
                        ) VALUES (?, ?, 'opening', ?, ?, ?, ?)
                        """,
                        (product_id, warehouse["id"], stock,
                         OPENING_REFERENCE_PREFIX + sku,
                         "Synthetic demo opening balance; separate from sales history.", now),
                    )
                    product = db.execute(
                        "SELECT * FROM products WHERE id = ?", (product_id,)
                    ).fetchone()
                else:
                    product_id = product["id"]
                    # Repair a partial run without changing any existing balance.
                    stock_row = db.execute(
                        "SELECT 1 FROM stock_levels WHERE product_id = ? AND warehouse_id = ?",
                        (product_id, product["warehouse_id"]),
                    ).fetchone()
                    if not stock_row and DEMO_MARKER in (product["description"] or ""):
                        db.execute(
                            "INSERT INTO stock_levels(product_id, warehouse_id, on_hand, updated_at) VALUES (?, ?, ?, ?)",
                            (product_id, product["warehouse_id"], product["current_stock"], now),
                        )
                    movement = db.execute(
                        "SELECT 1 FROM inventory_movements WHERE reference = ?",
                        (OPENING_REFERENCE_PREFIX + sku,),
                    ).fetchone()
                    if not movement and DEMO_MARKER in (product["description"] or ""):
                        db.execute(
                            """
                            INSERT INTO inventory_movements (
                                product_id, warehouse_id, movement_type, quantity,
                                reference, notes, created_at
                            ) VALUES (?, ?, 'opening', ?, ?, ?, ?)
                            """,
                            (product_id, product["warehouse_id"], product["current_stock"],
                             OPENING_REFERENCE_PREFIX + sku,
                             "Synthetic demo opening balance; separate from sales history.", now),
                        )

                history_days = DEAD_STOCK_HISTORY_DAYS if requested_sku == "BIS1LPET002" else HISTORY_DAYS
                last_day = today - timedelta(days=HISTORY_DAYS - history_days)
                for offset in range((last_day - start).days + 1):
                    transaction_day = start + timedelta(days=offset)
                    quantity = _sales_quantity(sku, mean_sales, transaction_day)
                    if quantity is None:
                        continue
                    invoice = f"RIQDEMO-{sku}-{transaction_day:%Y%m%d}"
                    duplicate = db.execute(
                        """
                        SELECT 1 FROM sales_transactions
                        WHERE invoice = ? AND product_sku = ? AND transaction_date = ?
                          AND warehouse_id = ?
                        """,
                        (invoice, sku, transaction_day.isoformat(), product["warehouse_id"]),
                    ).fetchone()
                    if duplicate:
                        continue
                    db.execute(
                        """
                        INSERT INTO sales_transactions (
                            transaction_date, invoice, product_id, product_sku,
                            product_name, category, warehouse, supplier, quantity,
                            unit_price, purchase_price, discount, promotion, weather,
                            is_holiday, festival, region, customer_rating,
                            returned_quantity, created_at, warehouse_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, 0, 0, 'Clear',
                                  0, '', 'North India', 4.5, 0, ?, ?)
                        """,
                        (transaction_day.isoformat(), invoice, product_id, sku, name,
                         category, warehouse["name"], quantity, sell, buy, now,
                         product["warehouse_id"]),
                    )
                    inserted_sales += 1

                seeded.append((sku, product_id, product["current_stock"]))

            db.commit()
            return {
                "inserted_products": inserted_products,
                "inserted_sales": inserted_sales,
                "substitutions": substitutions,
                "seeded": seeded,
            }
        except Exception:
            db.rollback()
            raise


if __name__ == "__main__":
    result = seed()
    print(f"New products inserted: {result['inserted_products']}")
    print(f"Synthetic sales transactions inserted: {result['inserted_sales']}")
    for requested, chosen in result["substitutions"]:
        print(f"SKU substitution: {requested} -> {chosen}")
