import pandas as pd

from database import get_db


def get_sales_dataframe():
    """
    Load mapped sales transactions from the database.

    Only sales rows with valid product_id and warehouse_id
    are used for demand intelligence.
    """

    rows = get_db().execute(
        """
        SELECT
            transaction_date,
            product_id,
            product_sku,
            product_name,
            category,
            warehouse_id,
            warehouse,
            quantity,
            returned_quantity,
            discount,
            promotion,
            is_holiday
        FROM sales_transactions
        WHERE product_id IS NOT NULL
          AND warehouse_id IS NOT NULL
        ORDER BY transaction_date
        """
    ).fetchall()

    if not rows:
        raise ValueError(
            "No mapped sales data found. "
            "Import sales data with valid Product ID and Warehouse."
        )

    return pd.DataFrame([dict(row) for row in rows])


def build_daily_demand():
    """
    Convert transaction-level sales into daily demand.

    Grain:
        Product × Warehouse × Date

    Example:
        Pepsi 500ml × Delhi × 2025-08-01 → 183 units
    """

    frame = get_sales_dataframe()

    frame["transaction_date"] = pd.to_datetime(
        frame["transaction_date"],
        errors="coerce",
    )

    frame["quantity"] = pd.to_numeric(
        frame["quantity"],
        errors="coerce",
    ).fillna(0)

    frame["returned_quantity"] = pd.to_numeric(
        frame["returned_quantity"],
        errors="coerce",
    ).fillna(0)

    frame["discount"] = pd.to_numeric(
        frame["discount"],
        errors="coerce",
    ).fillna(0)

    frame["promotion"] = pd.to_numeric(
        frame["promotion"],
        errors="coerce",
    ).fillna(0)

    frame["is_holiday"] = pd.to_numeric(
        frame["is_holiday"],
        errors="coerce",
    ).fillna(0)

    # Real demand = sold quantity - returned quantity
    frame["demand"] = (
        frame["quantity"] - frame["returned_quantity"]
    ).clip(lower=0)

    # Remove invalid dates
    frame = frame.dropna(
        subset=["transaction_date"]
    )

    if frame.empty:
        raise ValueError(
            "No valid transaction dates available."
        )

    # Convert timestamp to daily date
    frame["date"] = frame["transaction_date"].dt.normalize()

    # Aggregate transaction rows into daily demand
    daily = (
        frame.groupby(
            [
                "date",
                "product_id",
                "product_sku",
                "product_name",
                "category",
                "warehouse_id",
                "warehouse",
            ],
            as_index=False,
        )
        .agg(
            demand=("demand", "sum"),
            transactions=("demand", "count"),
            avg_discount=("discount", "mean"),
            promotion_rate=("promotion", "mean"),
            holiday_rate=("is_holiday", "mean"),
        )
    )

    daily["day_of_week"] = daily["date"].dt.dayofweek
    daily["day_of_month"] = daily["date"].dt.day
    daily["month"] = daily["date"].dt.month
    daily["week_of_year"] = (
        daily["date"].dt.isocalendar().week.astype(int)
    )
    daily["is_weekend"] = (
        daily["day_of_week"] >= 5
    ).astype(int)

    # Sort for time-series operations
    daily = daily.sort_values(
        [
            "product_id",
            "warehouse_id",
            "date",
        ]
    ).reset_index(drop=True)

    return daily


def build_complete_daily_demand():
    """
    Zero-fill missing dates for every observed
    Product × Warehouse combination.

    This is important for time-series forecasting because
    a missing sales row should normally mean zero demand,
    not that the date does not exist.
    """

    daily = build_daily_demand()

    result = []

    group_columns = [
        "product_id",
        "product_sku",
        "product_name",
        "category",
        "warehouse_id",
        "warehouse",
    ]

    for keys, group in daily.groupby(
        group_columns,
        dropna=False,
    ):

        (
            product_id,
            product_sku,
            product_name,
            category,
            warehouse_id,
            warehouse,
        ) = keys

        start_date = group["date"].min()
        end_date = group["date"].max()

        date_range = pd.date_range(
            start=start_date,
            end=end_date,
            freq="D",
        )

        base = pd.DataFrame(
            {
                "date": date_range,
                "product_id": product_id,
                "product_sku": product_sku,
                "product_name": product_name,
                "category": category,
                "warehouse_id": warehouse_id,
                "warehouse": warehouse,
            }
        )

        merged = base.merge(
            group,
            on=[
                "date",
                "product_id",
                "product_sku",
                "product_name",
                "category",
                "warehouse_id",
                "warehouse",
            ],
            how="left",
        )

        # Missing dates = zero demand
        merged["demand"] = (
            merged["demand"]
            .fillna(0)
            .clip(lower=0)
        )

        merged["transactions"] = (
            merged["transactions"]
            .fillna(0)
            .astype(int)
        )

        merged["avg_discount"] = (
            merged["avg_discount"]
            .fillna(0)
        )

        merged["promotion_rate"] = (
            merged["promotion_rate"]
            .fillna(0)
        )

        merged["holiday_rate"] = (
            merged["holiday_rate"]
            .fillna(0)
        )

        merged["day_of_week"] = (
            merged["date"].dt.dayofweek
        )

        merged["day_of_month"] = (
            merged["date"].dt.day
        )

        merged["month"] = (
            merged["date"].dt.month
        )

        merged["week_of_year"] = (
            merged["date"]
            .dt.isocalendar()
            .week
            .astype(int)
        )

        merged["is_weekend"] = (
            merged["day_of_week"] >= 5
        ).astype(int)

        result.append(merged)

    if not result:
        raise ValueError(
            "Unable to build complete daily demand dataset."
        )

    final = pd.concat(
        result,
        ignore_index=True,
    )

    final = final.sort_values(
        [
            "product_id",
            "warehouse_id",
            "date",
        ]
    ).reset_index(drop=True)

    return final


def get_demand_summary():
    """
    Return high-level statistics for the demand dataset.
    """

    daily = build_complete_daily_demand()

    return {
        "rows": int(len(daily)),
        "products": int(
            daily["product_id"].nunique()
        ),
        "warehouses": int(
            daily["warehouse_id"].nunique()
        ),
        "start_date": (
            daily["date"].min().date().isoformat()
        ),
        "end_date": (
            daily["date"].max().date().isoformat()
        ),
        "total_demand": int(
            daily["demand"].sum()
        ),
    }
def add_demand_features(daily):
    """
    Add time-series demand features.

    All lag and rolling features use only previous demand
    to prevent current-day demand leakage.
    """

    daily = daily.copy()

    group_columns = [
        "product_id",
        "warehouse_id",
    ]

    daily = daily.sort_values(
        group_columns + ["date"]
    ).reset_index(drop=True)

    # -------------------------
    # LAG FEATURES
    # -------------------------

    daily["lag_1"] = (
        daily.groupby(group_columns)["demand"]
        .shift(1)
    )

    daily["lag_7"] = (
        daily.groupby(group_columns)["demand"]
        .shift(7)
    )

    daily["lag_14"] = (
        daily.groupby(group_columns)["demand"]
        .shift(14)
    )

    daily["lag_28"] = (
        daily.groupby(group_columns)["demand"]
        .shift(28)
    )

    # -------------------------
    # ROLLING FEATURES
    # -------------------------

    daily["rolling_7"] = (
        daily.groupby(group_columns)["demand"]
        .transform(
            lambda x:
            x.shift(1)
            .rolling(7, min_periods=3)
            .mean()
        )
    )

    daily["rolling_14"] = (
        daily.groupby(group_columns)["demand"]
        .transform(
            lambda x:
            x.shift(1)
            .rolling(14, min_periods=5)
            .mean()
        )
    )

    daily["rolling_28"] = (
        daily.groupby(group_columns)["demand"]
        .transform(
            lambda x:
            x.shift(1)
            .rolling(28, min_periods=7)
            .mean()
        )
    )

    # -------------------------
    # DEMAND VOLATILITY
    # -------------------------

    daily["rolling_std_28"] = (
        daily.groupby(group_columns)["demand"]
        .transform(
            lambda x:
            x.shift(1)
            .rolling(28, min_periods=7)
            .std()
        )
    )

    # -------------------------
    # DEMAND TREND
    # -------------------------

    daily["demand_trend"] = (
        daily["rolling_7"]
        - daily["rolling_28"]
    )

    daily["demand_trend_pct"] = (
        daily["demand_trend"]
        / daily["rolling_28"].replace(0, pd.NA)
    )

    # -------------------------
    # CALENDAR FEATURES
    # -------------------------

    daily["is_month_start"] = (
        daily["date"].dt.is_month_start
    ).astype(int)

    daily["is_month_end"] = (
        daily["date"].dt.is_month_end
    ).astype(int)

    # -------------------------
    # DEMAND MOMENTUM
    # -------------------------

    daily["recent_vs_weekly"] = (
        daily["lag_1"]
        - daily["rolling_7"]
    )

    daily["weekly_vs_monthly"] = (
        daily["rolling_7"]
        - daily["rolling_28"]
    )

    return daily

def build_demand_features():
    """
    Build the complete daily demand dataset
    with forecasting features.
    """

    daily = build_complete_daily_demand()

    return add_demand_features(daily)
def test_demand_features():
    """
    Quick validation for the demand feature pipeline.
    """

    data = build_demand_features()

    print("\n===== DEMAND FEATURE TEST =====")
    print("Rows:", len(data))
    print("Products:", data["product_id"].nunique())
    print("Warehouses:", data["warehouse_id"].nunique())
    print("Date:", data["date"].min(), "to", data["date"].max())

    print("\nFeature columns:")
    print([
        "lag_1",
        "lag_7",
        "lag_14",
        "lag_28",
        "rolling_7",
        "rolling_14",
        "rolling_28",
        "rolling_std_28",
        "demand_trend",
        "demand_trend_pct",
        "recent_vs_weekly",
        "weekly_vs_monthly",
    ])

    print("\nSample:")
    print(
        data[
            [
                "date",
                "product_sku",
                "warehouse",
                "demand",
                "lag_1",
                "lag_7",
                "lag_28",
                "rolling_7",
                "rolling_28",
                "demand_trend",
            ]
        ].tail(10)
    )

    return data