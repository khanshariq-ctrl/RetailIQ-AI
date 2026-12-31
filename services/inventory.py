"""Shared inventory calculations backed by per-warehouse stock records."""

from database import get_db


def dashboard_inventory_metrics(warehouse_id=None):
    """Return active SKU count and sellable stock metrics without join inflation.

    Stock valuation uses purchase cost and on-hand less reserved, damaged and
    expired units. Products predating the stock ledger fall back to their legacy
    current_stock at their assigned warehouse.
    """
    db = get_db()
    row = db.execute(
        """
        WITH active_products AS (
            SELECT p.id, p.warehouse_id, p.purchase_price, p.reorder_level,
                   p.current_stock
            FROM products p WHERE p.is_active = 1
        ),
        all_locations AS (
            SELECT sl.product_id, sl.warehouse_id, p.reorder_level,
                   p.purchase_price, sl.on_hand, sl.reserved, sl.damaged, sl.expired
            FROM stock_levels sl JOIN products p ON p.id = sl.product_id
            WHERE p.is_active = 1
              AND (? IS NULL OR sl.warehouse_id = ?)
            UNION ALL
            SELECT p.id, p.warehouse_id, p.reorder_level, p.purchase_price,
                   p.current_stock, 0, 0, 0
            FROM active_products p
            WHERE NOT EXISTS (SELECT 1 FROM stock_levels sl
                              WHERE sl.product_id=p.id AND sl.warehouse_id=p.warehouse_id)
              AND (? IS NULL OR p.warehouse_id = ?)
        )
        SELECT
            COUNT(DISTINCT product_id) AS products,
            COALESCE(SUM(MAX(on_hand-reserved-damaged-expired, 0) * MAX(purchase_price, 0)), 0) AS inventory_value,
            COALESCE(SUM(MAX(on_hand-reserved-damaged-expired, 0)), 0) AS units,
            COALESCE(SUM(CASE WHEN MAX(on_hand-reserved-damaged-expired, 0) <= reorder_level THEN 1 ELSE 0 END), 0) AS low_stock
        FROM all_locations
        """,
        (warehouse_id, warehouse_id, warehouse_id, warehouse_id),
    ).fetchone()
    return dict(row)


def inventory_listing_counts(q="", stock="all"):
    """Counts for the current inventory filter and the full active catalogue."""
    db = get_db()
    conditions = ["p.is_active = 1"]
    params = []
    if q:
        conditions.append("(p.name LIKE ? OR p.sku LIKE ? OR p.category LIKE ?)")
        params.extend([f"%{q}%"] * 3)
    if stock == "low":
        conditions.append("MAX(COALESCE(sl.on_hand,p.current_stock)-COALESCE(sl.reserved,0)-COALESCE(sl.damaged,0)-COALESCE(sl.expired,0),0) <= p.reorder_level")
    elif stock == "healthy":
        conditions.append("MAX(COALESCE(sl.on_hand,p.current_stock)-COALESCE(sl.reserved,0)-COALESCE(sl.damaged,0)-COALESCE(sl.expired,0),0) > p.reorder_level")
    filtered = db.execute(
        "SELECT COUNT(*) FROM products p LEFT JOIN stock_levels sl ON sl.product_id=p.id AND sl.warehouse_id=p.warehouse_id WHERE " + " AND ".join(conditions), params
    ).fetchone()[0]
    total = db.execute("SELECT COUNT(*) FROM products WHERE is_active = 1").fetchone()[0]
    return {"filtered": filtered, "total": total}
