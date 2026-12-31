from datetime import date, datetime, timedelta

from database import get_db
from services.inventory import dashboard_inventory_metrics


def _month_start(value):
    return date(value.year, value.month, 1)


def _month_label(value):
    return value.strftime("%b %Y")


def _next_month(value):
    return date(value.year + (value.month == 12), 1 if value.month == 12 else value.month + 1, 1)


def dashboard_analytics(filters=None):
    """Build sales analytics from imported transaction rows and current inventory."""
    db = get_db()
    filters = filters or {}
    clauses, params = [], []
    date_from = filters.get("date_from", "")
    date_to = filters.get("date_to", "")
    warehouse = filters.get("warehouse", "")
    category = filters.get("category", "")
    if date_from:
        clauses.append("transaction_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("transaction_date < ?")
        params.append((datetime.strptime(date_to, "%Y-%m-%d").date() + timedelta(days=1)).isoformat())
    if warehouse:
        clauses.append("warehouse = ?")
        params.append(warehouse)
    if category:
        clauses.append("category = ?")
        params.append(category)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = db.execute(
        "SELECT * FROM sales_transactions" + where + " ORDER BY transaction_date, id", params
    ).fetchall()
    options = {
        "warehouses": [r["warehouse"] for r in db.execute("SELECT DISTINCT warehouse FROM sales_transactions WHERE warehouse IS NOT NULL AND trim(warehouse) != '' ORDER BY warehouse")],
        "categories": [r["category"] for r in db.execute("SELECT DISTINCT category FROM sales_transactions WHERE category IS NOT NULL AND trim(category) != '' ORDER BY category")],
    }
    if not rows:
        return {
            "has_data": False, "monthly": [], "categories": [], "top_products": [],
            "regions": [], "metrics": {}, "options": options, "filters": filters,
            "has_cost_data": False, "cost_data_complete": False,
        }

    revenue = cost = units = returned_units = 0
    has_cost_data = False
    monthly, products, categories, regions, product_profit = {}, {}, {}, {}, {}
    sold_skus = set()
    cost_data_complete = True
    transaction_dates = []
    for row in rows:
        quantity = max(0, int(row["quantity"] or 0))
        returned = max(0, int(row["returned_quantity"] or 0))
        net_quantity = max(0, quantity - returned)
        unit_price = max(0.0, float(row["unit_price"] or 0))
        purchase_price = max(0.0, float(row["purchase_price"] or 0))
        discount = min(1.0, max(0.0, float(row["discount"] or 0)))
        value = net_quantity * unit_price * (1 - discount)
        product_cost = net_quantity * purchase_price
        product_name = (row["product_name"] or "").strip() or "Unnamed product"
        category_name = (row["category"] or "").strip() or "Uncategorized"
        transaction_date = date.fromisoformat(row["transaction_date"][:10])
        transaction_dates.append(transaction_date)

        units += net_quantity
        returned_units += returned
        revenue += value
        cost += product_cost
        if net_quantity > 0:
            sold_skus.add((row["product_sku"] or "").strip() or product_name)
            if purchase_price > 0:
                has_cost_data = True
            else:
                cost_data_complete = False

        month = transaction_date.strftime("%Y-%m")
        monthly[month] = monthly.get(month, 0) + value
        products[product_name] = products.get(product_name, 0) + value
        categories[category_name] = categories.get(category_name, 0) + value
        if row["region"]:
            region = row["region"].strip() or "Unspecified region"
            regions[region] = regions.get(region, 0) + value
        product_profit[product_name] = product_profit.get(product_name, 0) + value - product_cost

    # Fill calendar months across the selected period (or observed period) with zero-sales months.
    first = date.fromisoformat(date_from) if date_from else min(transaction_dates)
    last = date.fromisoformat(date_to) if date_to else max(transaction_dates)
    cursor = _month_start(first)
    last_month = _month_start(last)
    while cursor <= last_month:
        monthly.setdefault(cursor.strftime("%Y-%m"), 0)
        cursor = _next_month(cursor)

    inventory = dashboard_inventory_metrics()
    has_region_data = bool(regions)
    active_regions = regions
    if not active_regions:
        active_regions = {}
        for row in rows:
            if row["warehouse"]:
                quantity = max(0, int(row["quantity"] or 0) - int(row["returned_quantity"] or 0))
                val = quantity * float(row["unit_price"] or 0) * (1 - float(row["discount"] or 0))
                active_regions[row["warehouse"]] = active_regions.get(row["warehouse"], 0) + val

    ranked_products = sorted(products.items(), key=lambda item: (-item[1], item[0].casefold()))[:5]
    cost_data_complete = cost_data_complete and has_cost_data
    return {
        "has_data": True,
        "metrics": {
            "revenue": round(revenue, 2),
            "profit": round(revenue - cost, 2) if revenue and cost_data_complete else None,
            "margin": (revenue - cost) / revenue * 100 if revenue and cost_data_complete else None,
            "inventory_value": inventory["inventory_value"], "inventory_units": inventory["units"],
            "active_products": inventory["products"], "low_stock": inventory["low_stock"] or 0,
            "units_sold": units, "returned_units": returned_units,
            "products_sold": len(sold_skus),
            "avg_daily_sales": revenue / max(1, len({d.isoformat() for d in transaction_dates})),
            "transaction_rows": len(rows),
        },
        "monthly": [{"label": _month_label(date.fromisoformat(k + "-01")), "value": round(v, 2)} for k, v in sorted(monthly.items())],
        "categories": [{"label": k, "value": round(v, 2)} for k, v in sorted(categories.items(), key=lambda x: (-x[1], x[0].casefold()))],
        "top_products": [{"label": k, "value": round(v, 2), "profit": round(product_profit[k], 2) if cost_data_complete else None} for k, v in ranked_products],
        "regions": [{"label": k, "value": round(v, 2)} for k, v in sorted(active_regions.items(), key=lambda x: (-x[1], x[0].casefold()))[:8]],
        "options": options, "filters": filters, "has_region_data": has_region_data,
        "has_cost_data": has_cost_data, "cost_data_complete": cost_data_complete,
    }


def inventory_segments(filters=None):
    db = get_db()
    filters = filters or {}
    join_clauses, params = ["s.product_sku=p.sku"], []
    if filters.get("date_from"):
        join_clauses.append("s.transaction_date >= ?")
        params.append(filters["date_from"])
    if filters.get("date_to"):
        join_clauses.append("s.transaction_date < ?")
        params.append((datetime.strptime(filters["date_to"], "%Y-%m-%d").date() + timedelta(days=1)).isoformat())
    if filters.get("warehouse"):
        join_clauses.append("s.warehouse = ?")
        params.append(filters["warehouse"])
    if filters.get("category"):
        join_clauses.append("s.category = ?")
        params.append(filters["category"])
    rows = db.execute("""SELECT p.id,p.name,p.sku,COALESCE(inv.current_stock,p.current_stock) AS current_stock,p.reorder_level,p.purchase_price,
        COALESCE(SUM(MAX(s.quantity-s.returned_quantity,0)),0) AS units_sold,
        COALESCE(SUM(MAX(s.quantity-s.returned_quantity,0)*s.unit_price*(1-s.discount)),0) AS revenue
        FROM products p LEFT JOIN (SELECT product_id,SUM(MAX(on_hand-reserved-damaged-expired,0)) AS current_stock FROM stock_levels GROUP BY product_id) inv ON inv.product_id=p.id
        LEFT JOIN sales_transactions s ON """ + " AND ".join(join_clauses) +
        " WHERE p.is_active=1 GROUP BY p.id", params).fetchall()
    total_revenue = sum(r["revenue"] for r in rows) or 1
    ranked = sorted(rows, key=lambda r: r["revenue"], reverse=True)
    cumulative = 0
    results = []
    for row in ranked:
        cumulative += row["revenue"] / total_revenue
        abc = "A" if cumulative <= .8 else "B" if cumulative <= .95 else "C"
        velocity = "Fast" if row["units_sold"] >= 100 else "Medium" if row["units_sold"] >= 30 else "Slow"
        results.append({**dict(row), "abc": abc, "velocity": velocity})
    return results
