from math import ceil

from database import get_db
from services.forecasting import forecast_product


def _safe_float(value, default=0.0):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return default


def _safe_int(value, default=0):
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return default


def _get_product(product_id):
    db = get_db()

    product = db.execute(
        """
        SELECT
            p.*,
            w.name AS warehouse_name,
            w.code AS warehouse_code
        FROM products p
        LEFT JOIN warehouses w
            ON w.id = p.warehouse_id
        WHERE p.id = ?
        """,
        (product_id,),
    ).fetchone()

    if not product:
        raise ValueError("Product does not exist.")

    return product


def _get_warehouse_stock(product):
    """
    Returns warehouse stock information from stock_levels when available.

    Falls back to products.current_stock if no stock_levels row exists.
    """

    db = get_db()

    try:
        row = db.execute(
            """
            SELECT
                COALESCE(on_hand, 0) AS on_hand,
                COALESCE(reserved, 0) AS reserved,
                COALESCE(damaged, 0) AS damaged,
                COALESCE(expired, 0) AS expired
            FROM stock_levels
            WHERE product_id = ?
              AND warehouse_id = ?
            LIMIT 1
            """,
            (
                product["id"],
                product["warehouse_id"],
            ),
        ).fetchone()
    except Exception:
        row = None

    if row:
        on_hand = _safe_int(row["on_hand"])
        reserved = _safe_int(row["reserved"])

        return {
            "on_hand": on_hand,
            "reserved": reserved,
            "damaged": _safe_int(row["damaged"]),
            "expired": _safe_int(row["expired"]),
            "available": max(0, on_hand - reserved - _safe_int(row["damaged"]) - _safe_int(row["expired"])),
            "source": "stock_levels",
        }

    current_stock = _safe_int(product["current_stock"])

    return {
        "on_hand": current_stock,
        "reserved": 0,
        "available": current_stock,
        "source": "products.current_stock",
    }


def _calculate_purchase_quantity(
    inventory_position,
    forecast_demand,
    safety_stock,
):
    """Replenish to horizon demand + safety stock from inventory position."""
    target_stock = ceil(max(0, forecast_demand) + max(0, safety_stock))
    return max(0, target_stock - max(0, inventory_position))


def _get_transfer_candidates(product, required_quantity):
    """
    Find warehouses that have stock available for the same SKU.

    This is intentionally conservative:
    - same product SKU
    - active warehouse
    - positive available stock
    """

    db = get_db()

    try:
        rows = db.execute(
            """
            SELECT
                sl.product_id,
                sl.warehouse_id,
                COALESCE(sl.on_hand, 0) AS on_hand,
                COALESCE(sl.reserved, 0) AS reserved,
                COALESCE(sl.damaged, 0) AS damaged,
                COALESCE(sl.expired, 0) AS expired,
                w.name AS warehouse_name,
                w.code AS warehouse_code
            FROM stock_levels sl
            JOIN warehouses w
                ON w.id = sl.warehouse_id
            JOIN products source_product
                ON source_product.id = sl.product_id
            WHERE source_product.sku = ?
              AND sl.warehouse_id != ?
              AND w.is_active = 1
              AND COALESCE(sl.on_hand, 0) > COALESCE(sl.reserved, 0) + COALESCE(sl.damaged,0) + COALESCE(sl.expired,0)
            ORDER BY
                (COALESCE(sl.on_hand, 0) - COALESCE(sl.reserved, 0)) DESC
            """,
            (
                product["sku"],
                product["warehouse_id"],
            ),
        ).fetchall()
    except Exception:
        return []

    candidates = []

    remaining = required_quantity

    for row in rows:
        available = max(
            0,
            _safe_int(row["on_hand"]) - _safe_int(row["reserved"]) - _safe_int(row["damaged"]) - _safe_int(row["expired"]),
        )

        if available <= 0:
            continue

        transfer_quantity = min(
            available,
            remaining,
        )

        candidates.append(
            {
                "warehouse_id": row["warehouse_id"],
                "warehouse_name": row["warehouse_name"],
                "warehouse_code": row["warehouse_code"],
                "available_stock": available,
                "transfer_quantity": transfer_quantity,
            }
        )

        remaining -= transfer_quantity

        if remaining <= 0:
            break

    return candidates


def decide_inventory_action(product_id, horizon_days=30, forecast_result=None):
    """
    Convert forecast + inventory state into an actionable decision.

    Possible actions:

        NO_ACTION
        BUY
        TRANSFER
    """

    product = _get_product(product_id)

    forecast = forecast_result or forecast_product(
        product_id=product_id,
        horizon_days=horizon_days,
    )

    stock = _get_warehouse_stock(product)

    available_stock = stock["available"]
    incoming_stock = max(0, _safe_int(forecast.get("incoming_stock")))
    inventory_position = available_stock + incoming_stock
    forecast_demand = _safe_float(forecast["demand"])
    daily_demand = _safe_float(forecast["daily"])
    safety_stock = _safe_float(forecast["safety_stock"])
    reorder_point = _safe_float(forecast["reorder_point"])
    lead_time_demand = _safe_float(
        forecast.get("lead_time_demand")
    )
    projected_stock = _safe_float(
        forecast.get("projected_stock")
    )

    risk = str(
        forecast.get("risk") or ""
    ).strip()

    if risk.lower() == "dead stock":
        return {
            "product_id": product_id,
            "product_name": product["name"],
            "sku": product["sku"],
            "warehouse_id": product["warehouse_id"],
            "warehouse": product["warehouse_name"],
            "action": "NO_ACTION",
            "priority": "NORMAL",
            "reason": forecast.get("risk_reason") or (
                "This product is non-moving; review existing stock "
                "before placing another purchase."
            ),
            "current_stock": available_stock,
            "incoming_stock": incoming_stock,
            "inventory_position": inventory_position,
            "forecast_demand": round(forecast_demand),
            "daily_demand": round(daily_demand, 2),
            "safety_stock": round(safety_stock),
            "reorder_point": round(reorder_point),
            "projected_stock": round(projected_stock),
            "recommended_quantity": 0,
            "purchase_quantity": 0,
            "transfer_quantity": 0,
            "risk": risk,
            "forecast": forecast,
        }

    # ---------------------------------------------------------
    # 1. Calculate required stock
    # ---------------------------------------------------------

    target_stock = ceil(
        forecast_demand + safety_stock
    )

    required_quantity = max(
        0,
        target_stock - inventory_position,
    )

    purchase_quantity = _calculate_purchase_quantity(
        inventory_position=inventory_position,
        forecast_demand=forecast_demand,
        safety_stock=safety_stock,
    )

    # ---------------------------------------------------------
    # 2. Determine whether inventory needs intervention
    # ---------------------------------------------------------

    intervention_required = any(
        [
            risk.lower() in {
                "stockout risk",
                "low stock",
                "dead stock",
                "overstock",
            },
            inventory_position <= reorder_point,
            projected_stock < safety_stock,
        ]
    )

    # ---------------------------------------------------------
    # 3. No-action case
    # ---------------------------------------------------------

    if not intervention_required:
        return {
            "product_id": product_id,
            "product_name": product["name"],
            "sku": product["sku"],
            "warehouse_id": product["warehouse_id"],
            "warehouse": product["warehouse_name"],
            "action": "NO_ACTION",
            "priority": "NORMAL",
            "reason": (
                "Current inventory is sufficient for the "
                "forecast horizon and no immediate "
                "replenishment action is required."
            ),
            "current_stock": available_stock,
            "incoming_stock": incoming_stock,
            "inventory_position": inventory_position,
            "forecast_demand": round(forecast_demand),
            "daily_demand": round(daily_demand, 2),
            "safety_stock": round(safety_stock),
            "reorder_point": round(reorder_point),
            "projected_stock": round(projected_stock),
            "recommended_quantity": 0,
            "purchase_quantity": 0,
            "transfer_quantity": 0,
            "risk": risk,
            "forecast": forecast,
        }

    # ---------------------------------------------------------
    # 4. Required quantity exists
    # ---------------------------------------------------------

    required_quantity = max(
        required_quantity,
        purchase_quantity,
    )

    # ---------------------------------------------------------
    # 5. Try transfer before purchase
    # ---------------------------------------------------------

    transfer_candidates = _get_transfer_candidates(
        product=product,
        required_quantity=required_quantity,
    )

    total_transfer_available = sum(
        candidate["transfer_quantity"]
        for candidate in transfer_candidates
    )

    if total_transfer_available > 0:
        transfer_quantity = min(
            required_quantity,
            total_transfer_available,
        )

        remaining_after_transfer = max(
            0,
            required_quantity - transfer_quantity,
        )

        if remaining_after_transfer == 0:
            action = "TRANSFER"
            priority = "HIGH"
            reason = (
                "Forecasted demand and inventory risk require "
                "replenishment. Another warehouse has sufficient "
                "available stock, so transfer is recommended "
                "before purchasing new stock."
            )
        else:
            action = "TRANSFER_AND_BUY"
            priority = "CRITICAL"
            reason = (
                "Inventory risk requires replenishment. Available "
                "warehouse stock can cover part of the requirement, "
                "while the remaining quantity should be purchased."
            )

        return {
            "product_id": product_id,
            "product_name": product["name"],
            "sku": product["sku"],
            "warehouse_id": product["warehouse_id"],
            "warehouse": product["warehouse_name"],
            "action": action,
            "priority": priority,
            "reason": reason,
            "current_stock": available_stock,
            "incoming_stock": incoming_stock,
            "inventory_position": inventory_position,
            "forecast_demand": round(forecast_demand),
            "daily_demand": round(daily_demand, 2),
            "safety_stock": round(safety_stock),
            "reorder_point": round(reorder_point),
            "projected_stock": round(projected_stock),
            "recommended_quantity": required_quantity,
            "purchase_quantity": remaining_after_transfer,
            "transfer_quantity": transfer_quantity,
            "transfer_candidates": transfer_candidates,
            "risk": risk,
            "forecast": forecast,
        }

    # ---------------------------------------------------------
    # 6. No transfer available → BUY
    # ---------------------------------------------------------

    return {
        "product_id": product_id,
        "product_name": product["name"],
        "sku": product["sku"],
        "warehouse_id": product["warehouse_id"],
        "warehouse": product["warehouse_name"],
        "action": "BUY",
        "priority": (
            "CRITICAL"
            if risk.lower() == "stockout risk"
            else "HIGH"
        ),
        "reason": (
            "Forecasted demand is higher than available inventory "
            "and no suitable warehouse transfer is available. "
            "Purchase replenishment is recommended."
        ),
        "current_stock": available_stock,
            "incoming_stock": incoming_stock,
            "inventory_position": inventory_position,
        "forecast_demand": round(forecast_demand),
        "daily_demand": round(daily_demand, 2),
        "safety_stock": round(safety_stock),
        "reorder_point": round(reorder_point),
        "projected_stock": round(projected_stock),
        "recommended_quantity": required_quantity,
        "purchase_quantity": purchase_quantity,
        "transfer_quantity": 0,
        "transfer_candidates": [],
        "risk": risk,
        "forecast": forecast,
    }


def test_decision_engine(product_id=1, horizon_days=30):
    result = decide_inventory_action(
        product_id=product_id,
        horizon_days=horizon_days,
    )

    print("\n===== RETAILIQ DECISION ENGINE =====")
    print("Product:", result["product_name"])
    print("SKU:", result["sku"])
    print("Warehouse:", result["warehouse"])
    print("Current Stock:", result["current_stock"])
    print("Forecast Demand:", result["forecast_demand"])
    print("Daily Demand:", result["daily_demand"])
    print("Safety Stock:", result["safety_stock"])
    print("Reorder Point:", result["reorder_point"])
    print("Projected Stock:", result["projected_stock"])
    print("Risk:", result["risk"])
    print("ACTION:", result["action"])
    print("Priority:", result["priority"])
    print("Recommended Quantity:", result["recommended_quantity"])
    print("Purchase Quantity:", result["purchase_quantity"])
    print("Transfer Quantity:", result["transfer_quantity"])
    print("Reason:", result["reason"])

    if result.get("transfer_candidates"):
        print("\nTransfer Candidates:")

        for candidate in result["transfer_candidates"]:
            print(
                "-",
                candidate["warehouse_name"],
                "| Available:",
                candidate["available_stock"],
                "| Transfer:",
                candidate["transfer_quantity"],
            )

    return result
