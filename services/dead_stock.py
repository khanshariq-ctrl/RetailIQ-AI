"""Explainable movement classifications derived from mapped sales and stock."""

from datetime import date, timedelta

from flask import current_app

from database import get_db


def analyze_inventory_movement():
    db = get_db()
    today = date.today()
    recent_start = (today - timedelta(days=30)).isoformat()
    rows = db.execute("""
        SELECT p.id AS product_id,p.sku,p.name,p.category,p.created_at,
               w.id AS warehouse_id,w.name AS warehouse_name,p.purchase_price,
               sl.on_hand,sl.reserved,sl.damaged,sl.expired,
               MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired,0) AS sellable_stock,
               COUNT(s.id) AS sale_rows,
               COALESCE(SUM(MAX(s.quantity-s.returned_quantity,0)),0) AS net_units,
               MIN(s.transaction_date) AS first_sale,
               MAX(s.transaction_date) AS last_sale,
               COALESCE(SUM(CASE WHEN s.transaction_date>=? THEN MAX(s.quantity-s.returned_quantity,0) ELSE 0 END),0) AS recent_30_units,
               (SELECT COUNT(*) FROM sales_transactions u
                WHERE u.product_id IS NULL AND upper(u.product_sku)=upper(p.sku)
                  AND (u.warehouse_id=sl.warehouse_id OR u.warehouse_id IS NULL)) AS unmapped_sku_rows
        FROM stock_levels sl
        JOIN products p ON p.id=sl.product_id AND p.is_active=1
        JOIN warehouses w ON w.id=sl.warehouse_id
        LEFT JOIN sales_transactions s ON s.product_id=p.id AND s.warehouse_id=sl.warehouse_id
        GROUP BY p.id,sl.warehouse_id ORDER BY p.name,w.name
    """, (recent_start,)).fetchall()

    slow_days = max(1, int(current_app.config.get("SLOW_MOVING_DAYS", 30)))
    non_moving_days = max(slow_days, int(current_app.config.get("NON_MOVING_DAYS", 90)))
    fast_units = max(1, int(current_app.config.get("FAST_MOVING_30D_UNITS", 30)))
    normal_units = max(1, int(current_app.config.get("NORMAL_MOVING_30D_UNITS", 3)))
    results = []
    for row in rows:
        item = dict(row)
        item["days_since_last_sale"] = None
        item["observation_days"] = 0
        if item["last_sale"]:
            last_sale = date.fromisoformat(item["last_sale"][:10])
            item["days_since_last_sale"] = max(0, (today-last_sale).days)
            first_sale = date.fromisoformat(item["first_sale"][:10])
            item["observation_days"] = max(1, (last_sale-first_sale).days+1)

        if item["sellable_stock"] <= 0:
            category, reason, evidence = "No sellable stock", "No available units are tied up at this location.", "High"
        elif not item["sale_rows"] and item["unmapped_sku_rows"]:
            category, reason, evidence = "Insufficient mapped history", f"{item['unmapped_sku_rows']} SKU sales rows are not mapped to a product/location.", "Low"
        elif not item["sale_rows"] or item["observation_days"] < non_moving_days:
            category, reason, evidence = "Insufficient history", "Mapped sales coverage is too short to support a non-moving classification.", "Low"
        elif item["days_since_last_sale"] >= non_moving_days:
            category, reason, evidence = "Potential dead stock", f"{item['days_since_last_sale']} days since the last mapped sale; threshold is {non_moving_days} days.", "Moderate"
        elif item["days_since_last_sale"] >= slow_days:
            category, reason, evidence = "Non-moving", f"{item['days_since_last_sale']} days since the last mapped sale; threshold is {slow_days} days.", "Moderate"
        elif item["recent_30_units"] >= fast_units:
            category, reason, evidence = "Fast-moving", f"{item['recent_30_units']} net units sold in the last 30 days.", "High"
        elif item["recent_30_units"] >= normal_units:
            category, reason, evidence = "Normal-moving", f"{item['recent_30_units']} net units sold in the last 30 days.", "Moderate"
        else:
            category, reason, evidence = "Slow-moving", f"Only {item['recent_30_units']} net units sold in the last 30 days.", "Moderate"

        item["movement_class"] = category
        item["reason"] = reason
        item["evidence_quality"] = evidence
        item["inventory_cost"] = item["sellable_stock"] * max(0, item["purchase_price"] or 0)
        item["recommendation"] = (
            "Pause replenishment and review seasonality, lifecycle, and location fit before an approved clearance decision."
            if category == "Potential dead stock" else
            "Review replenishment quantities and recent sell-through; compare demand at other locations before moving stock."
            if category in ("Non-moving", "Slow-moving") else
            "Resolve the sales mapping gap before acting." if category == "Insufficient mapped history" else
            "No movement action suggested from this evidence."
        )
        results.append(item)
    return results
