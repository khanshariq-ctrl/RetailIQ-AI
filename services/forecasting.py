import json
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from datetime import datetime
from threading import RLock
from time import perf_counter

from flask import current_app, g

import joblib
import numpy as np
import pandas as pd

from sklearn.compose import ColumnTransformer
from sklearn.ensemble import (
    ExtraTreesRegressor,
    GradientBoostingRegressor,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import TimeSeriesSplit, cross_val_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.decomposition import PCA
from sklearn.feature_selection import SelectKBest, f_regression
from sklearn.tree import DecisionTreeRegressor

from database import get_db, utcnow
from services.demand import build_demand_features, build_complete_daily_demand


FEATURES = [
    "day_of_week",
    "month",
    "is_weekend",
    "promotion",
    "is_holiday",
    "discount",
    "category",
    "warehouse",
    "weather",
]


_MODEL_CACHE_LOCK = RLock()


def _forecast_artifact_path():
    return Path(current_app.root_path) / "models" / "forecast_model.joblib"


@lru_cache(maxsize=4)
def _load_forecast_model(artifact_path, modified_ns, changed_ns, size):
    """Load a forecast artifact once per file version in this process."""
    return joblib.load(artifact_path)


def _get_forecast_model(artifact):
    artifact_path = artifact.resolve()
    stat = artifact_path.stat()
    # Guard cache misses so simultaneous first requests do not deserialize
    # the same large model more than once.
    with _MODEL_CACHE_LOCK:
        return _load_forecast_model(
            str(artifact_path), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
        )


def _get_request_demand_history():
    """Reuse one fresh database snapshot for forecasts in the current request."""
    if not hasattr(g, "_retailiq_demand_history"):
        g._retailiq_demand_history = build_complete_daily_demand()
    return g._retailiq_demand_history


def sales_dataframe():
    """
    Build the forecasting dataset at:

        Product × Warehouse × Date

    The dataset comes from the demand intelligence pipeline,
    which already creates daily demand, zero-filled dates,
    lag features and rolling features.
    """

    frame = build_demand_features()

    if frame.empty:
        raise ValueError(
            "No demand data available. "
            "Import sales data before training a forecast model."
        )

    frame["target_demand"] = (
        pd.to_numeric(
            frame["demand"],
            errors="coerce",
        )
        .fillna(0)
        .clip(lower=0)
    )

    # Replace infinite values created by percentage/trend features.
    frame = frame.replace(
        [np.inf, -np.inf],
        np.nan,
    )

    return frame


def _pipeline(model):
    numeric = [
        "day_of_week",
        "month",
        "is_weekend",
        "promotion",
        "is_holiday",
        "discount",
    ]

    categorical = [
        "category",
        "warehouse",
        "weather",
    ]

    preprocessor = ColumnTransformer(
        [
            (
                "numeric",
                Pipeline(
                    [
                        (
                            "imputer",
                            SimpleImputer(strategy="median"),
                        ),
                        (
                            "scale",
                            StandardScaler(),
                        ),
                    ]
                ),
                numeric,
            ),
            (
                "categorical",
                Pipeline(
                    [
                        (
                            "imputer",
                            SimpleImputer(strategy="most_frequent"),
                        ),
                        (
                            "encode",
                            OneHotEncoder(
                                handle_unknown="ignore",
                                sparse_output=False,
                            ),
                        ),
                    ]
                ),
                categorical,
            ),
        ]
    )

    return Pipeline(
        [
            ("preprocessor", preprocessor),
            (
                "feature_selection",
                SelectKBest(f_regression, k="all"),
            ),
            (
                "pca",
                PCA(
                    n_components=0.95,
                    random_state=42,
                ),
            ),
            ("model", model),
        ]
    )


def _calculate_wape(y_true, y_pred):
    """
    Weighted Absolute Percentage Error.

    WAPE = sum(|actual - predicted|)
           / sum(|actual|)
    """

    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)

    denominator = np.sum(np.abs(y_true))

    if denominator == 0:
        return None

    return float(
        np.sum(np.abs(y_true - y_pred))
        / denominator
    )


def _calculate_bias(y_true, y_pred):
    """
    Forecast bias.

    Positive  -> model is over-forecasting.
    Negative  -> model is under-forecasting.
    """

    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)

    denominator = np.sum(np.abs(y_true))

    if denominator == 0:
        return None

    return float(
        np.sum(y_pred - y_true)
        / denominator
        * 100
    )


def _evaluate_predictions(y_true, y_pred):
    """
    Calculate the main forecasting metrics.
    """

    return {
        "mae": float(
            mean_absolute_error(
                y_true,
                y_pred,
            )
        ),
        "rmse": float(
            np.sqrt(
                mean_squared_error(
                    y_true,
                    y_pred,
                )
            )
        ),
        "wape": (lambda value: value * 100 if value is not None else None)(
            _calculate_wape(y_true, y_pred)
        ),
        "bias": _calculate_bias(y_true, y_pred),
        "r2": (
            float(r2_score(y_true, y_pred))
            if len(y_true) > 1 and float(np.var(y_true)) > 0
            else None
        ),
    }


def model_selection_summary(metrics, selected_name="Random Forest"):
    """Explain measured validation outcomes without reselecting the model."""
    trained = [row for row in metrics if row.get("status") != "Baseline"]
    selected = next((row for row in trained if row.get("name", row.get("model")) == selected_name), None)
    if not selected:
        return f"{selected_name} remains the production model under the configured selection policy."
    def best_by(key, absolute=False):
        available = [row for row in trained if row.get(key) is not None]
        return min(available, key=lambda row: abs(row[key]) if absolute else row[key]) if available else None
    mae = best_by("mae")
    rmse = best_by("rmse")
    wape = best_by("wape")
    bias = best_by("bias", absolute=True)
    def part(label, row, key, suffix=""):
        return f"{label}: {row.get('name', row.get('model'))} ({row[key]:.2f}{suffix})" if row and row.get(key) is not None else f"{label}: unavailable"
    def fmt(value, signed=False):
        return "unavailable" if value is None else (f"{value:+.2f}" if signed else f"{value:.2f}")
    return (
        f"{selected_name} remains the production model under the configured selection policy. "
        f"Its holdout MAE is {fmt(selected.get('mae'))}, RMSE {fmt(selected.get('rmse'))}, "
        f"WAPE {fmt(selected.get('wape'))}%, and bias {fmt(selected.get('bias'), signed=True)}%. "
        + "; ".join((part("Lowest MAE", mae, "mae"), part("Lowest RMSE", rmse, "rmse"),
                     part("Lowest WAPE", wape, "wape", "%"), part("Smallest absolute bias", bias, "bias", "%")))
        + "."
    )


def _naive_lag7_predictions(frame):
    """
    Weekly naive baseline.

    Prediction for a day = demand from 7 days earlier.
    """

    return frame["lag_7"].fillna(
        frame["rolling_7"]
    )


def _build_forecast_pipeline(model):
    """
    Build preprocessing + forecasting model.

    Numeric features are median-imputed.

    Categorical features are one-hot encoded.

    No PCA is used here because the new feature set contains
    meaningful time-series variables that we want to preserve.
    """

    numeric_features = [
        "day_of_week",
        "day_of_month",
        "month",
        "week_of_year",
        "is_weekend",
        "is_month_start",
        "is_month_end",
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
        "avg_discount",
        "promotion_rate",
        "holiday_rate",
    ]

    categorical_features = [
        "category",
        "warehouse",
        "product_sku",
    ]

    numeric_pipeline = Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(
                    strategy="median"
                ),
            ),
            (
                "scaler",
                StandardScaler(),
            ),
        ]
    )

    categorical_pipeline = Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(
                    strategy="most_frequent"
                ),
            ),
            (
                "onehot",
                OneHotEncoder(
                    handle_unknown="ignore",
                    sparse_output=False,
                ),
            ),
        ]
    )

    preprocessor = ColumnTransformer(
        transformers=[
            (
                "numeric",
                numeric_pipeline,
                numeric_features,
            ),
            (
                "categorical",
                categorical_pipeline,
                categorical_features,
            ),
        ]
    )

    return Pipeline(
        steps=[
            (
                "preprocessor",
                preprocessor,
            ),
            (
                "model",
                model,
            ),
        ]
    )


def train_forecast_model(created_by=None):
    """
    Train the RetailIQ demand forecasting engine.

    Forecasting grain:

        Product × Warehouse × Date

    Validation strategy:

        Chronological train/test split
        +
        TimeSeriesSplit cross-validation

    Metrics:

        MAE
        RMSE
        WAPE
        Bias
        R²

    A weekly naive baseline using lag_7 is also calculated
    for comparison.
    """

    frame = sales_dataframe()

    if len(frame) < 100:
        raise ValueError(
            "At least 100 daily demand records are required "
            "for forecasting model training."
        )

    # ---------------------------------------------------------
    # PREPARE DATA
    # ---------------------------------------------------------

    frame = frame.copy()

    frame["date"] = pd.to_datetime(
        frame["date"],
        errors="coerce",
    )

    frame = frame.dropna(
        subset=[
            "date",
            "target_demand",
        ]
    )

    # Remove the initial period where long-lag features
    # are not available.
    frame = frame.dropna(
        subset=[
            "lag_28",
            "rolling_28",
        ]
    )

    frame = frame.sort_values(
        [
            "date",
            "product_id",
            "warehouse_id",
        ]
    ).reset_index(drop=True)

    if len(frame) < 100:
        raise ValueError(
            "Not enough usable daily records after preparing "
            "time-series features."
        )

    # ---------------------------------------------------------
    # FEATURES
    # ---------------------------------------------------------

    FEATURES = [
        "day_of_week",
        "day_of_month",
        "month",
        "week_of_year",
        "is_weekend",
        "is_month_start",
        "is_month_end",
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
        "avg_discount",
        "promotion_rate",
        "holiday_rate",
        "category",
        "warehouse",
        "product_sku",
    ]

    missing_features = [
        column
        for column in FEATURES
        if column not in frame.columns
    ]

    if missing_features:
        raise ValueError(
            "Forecast feature columns are missing: "
            + ", ".join(missing_features)
        )

    X = frame[FEATURES]
    y = frame["target_demand"]

    # ---------------------------------------------------------
    # CHRONOLOGICAL SPLIT
    # ---------------------------------------------------------

    unique_dates = sorted(
        frame["date"].dt.normalize().unique()
    )

    if len(unique_dates) < 30:
        raise ValueError(
            "At least 30 unique dates are required "
            "for time-series validation."
        )

    split_index = int(
        len(unique_dates) * 0.80
    )

    split_date = unique_dates[split_index]

    train_mask = (
        frame["date"].dt.normalize()
        < split_date
    )

    test_mask = ~train_mask

    X_train = frame.loc[
        train_mask,
        FEATURES,
    ]

    y_train = frame.loc[
        train_mask,
        "target_demand",
    ]

    X_test = frame.loc[
        test_mask,
        FEATURES,
    ]

    y_test = frame.loc[
        test_mask,
        "target_demand",
    ]

    if len(X_train) == 0 or len(X_test) == 0:
        raise ValueError(
            "Chronological train/test split produced "
            "an empty dataset."
        )

    # ---------------------------------------------------------
    # NAIVE BASELINE
    # ---------------------------------------------------------

    baseline_frame = frame.loc[
        test_mask
    ].copy()

    baseline_prediction = (
        _naive_lag7_predictions(
            baseline_frame
        )
    )

    baseline_metrics = _evaluate_predictions(
        y_test,
        baseline_prediction,
    )

    baseline_metrics["model"] = (
        "Weekly Naive Baseline"
    )
    baseline_metrics.update(name="Weekly Naive Baseline", cv_mae=None,
                            training_seconds=None, selected=False, status="Baseline")
    moving_average_metrics = _evaluate_predictions(
        y_test, baseline_frame["rolling_7"].fillna(0)
    )
    moving_average_metrics.update(name="7-day Moving Average", model="7-day Moving Average",
                                  cv_mae=None, training_seconds=None, selected=False, status="Baseline")

    # ---------------------------------------------------------
    # MODEL CANDIDATES
    # ---------------------------------------------------------

    candidates = {
        "Linear Regression": LinearRegression(),

        "Decision Tree": DecisionTreeRegressor(
            max_depth=12, min_samples_leaf=3, random_state=42,
        ),

        "Random Forest": RandomForestRegressor(
            n_estimators=300,
            random_state=42,
            n_jobs=-1,
            min_samples_leaf=2,
        ),

        "Extra Trees": ExtraTreesRegressor(
            n_estimators=250, random_state=42, n_jobs=-1, min_samples_leaf=2,
        ),

        "Gradient Boosting": GradientBoostingRegressor(
            n_estimators=250,
            learning_rate=0.05,
            max_depth=3,
            random_state=42,
        ),
    }

    # Optional XGBoost
    try:

        from xgboost import XGBRegressor

        candidates["XGBoost"] = XGBRegressor(
            n_estimators=300,
            learning_rate=0.05,
            max_depth=5,
            subsample=0.85,
            colsample_bytree=0.85,
            objective="reg:squarederror",
            random_state=42,
            n_jobs=-1,
        )

    except Exception:

        pass

    # ---------------------------------------------------------
    # TIME-SERIES CROSS VALIDATION
    # ---------------------------------------------------------

    cv_splits = 4

    train_dates = sorted(frame.loc[train_mask, "date"].unique())
    if len(train_dates) < 60:
        cv_splits = 3

    tscv = TimeSeriesSplit(
        n_splits=min(cv_splits, len(train_dates) - 1)
    )

    results = [baseline_metrics, moving_average_metrics]
    trained_pipelines = {}

    for model_name, model in candidates.items():
        started = perf_counter()

        pipeline = _build_forecast_pipeline(
            model
        )

        # ---------------------------------------------
        # Cross-validation
        # ---------------------------------------------

        cv_mae_scores = []

        for cv_train_idx, cv_valid_idx in tscv.split(np.asarray(train_dates)):
            cv_train_dates = set(np.asarray(train_dates)[cv_train_idx])
            cv_valid_dates = set(np.asarray(train_dates)[cv_valid_idx])
            cv_train_mask = frame["date"].isin(cv_train_dates)
            cv_valid_mask = frame["date"].isin(cv_valid_dates)
            X_cv_train = frame.loc[cv_train_mask, FEATURES]
            y_cv_train = frame.loc[cv_train_mask, "target_demand"]
            X_cv_valid = frame.loc[cv_valid_mask, FEATURES]
            y_cv_valid = frame.loc[cv_valid_mask, "target_demand"]

            cv_pipeline = _build_forecast_pipeline(
                model
            )

            cv_pipeline.fit(
                X_cv_train,
                y_cv_train,
            )

            cv_prediction = cv_pipeline.predict(
                X_cv_valid
            )

            cv_mae_scores.append(
                mean_absolute_error(
                    y_cv_valid,
                    cv_prediction,
                )
            )

        cv_mae = float(
            np.mean(cv_mae_scores)
        )

        # ---------------------------------------------
        # Final training on training period
        # ---------------------------------------------

        pipeline.fit(
            X_train,
            y_train,
        )

        prediction = pipeline.predict(
            X_test
        )

        metrics = _evaluate_predictions(
            y_test,
            prediction,
        )

        metrics["model"] = model_name
        metrics["name"] = model_name
        metrics["cv_mae"] = cv_mae
        metrics["training_seconds"] = round(perf_counter() - started, 3)
        metrics["selected"] = False
        metrics["status"] = "Evaluated"

        results.append(metrics)
        trained_pipelines[model_name] = pipeline

    # ---------------------------------------------------------
    # FINAL MODEL
    # ---------------------------------------------------------

    # Random Forest is the explicitly selected production model. Evaluation
    # results remain visible even when another model scores better.
    best_metrics = next((item for item in results if item["name"] == "Random Forest"), None)
    best_pipeline = trained_pipelines.get("Random Forest")
    if best_pipeline is None or best_metrics is None:
        raise ValueError(
            "The selected Random Forest model could not be trained."
        )
    best_metrics["selected"] = True
    best_metrics["status"] = "Selected production model"
    baseline_comparator = min(
        (baseline_metrics, moving_average_metrics),
        key=lambda item: item["wape"] if item["wape"] is not None else float("inf"),
    )
    improvement = {
        metric: ((baseline_comparator[metric] - best_metrics[metric]) / baseline_comparator[metric] * 100)
        if baseline_comparator[metric] not in (None, 0) and best_metrics[metric] is not None else None
        for metric in ("mae", "rmse", "wape")
    }
    selection_note = model_selection_summary(results, "Random Forest")

    artifact_dir = Path(current_app.root_path) / "models"
    artifact_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    artifact_path = artifact_dir / "forecast_model.joblib"

    artifact = {
        "pipeline": best_pipeline,
        "features": FEATURES,
        "trained_at": utcnow(),
        "model_name": best_metrics["model"],
        "target": "daily_demand",
        "grain": "product_warehouse_date",
        "metrics": best_metrics,
        "baseline": baseline_comparator,
    }

    # ---------------------------------------------------------
    # SAVE ML RUN
    # ---------------------------------------------------------

    db = get_db()

    run_metrics = {
        "best_model": best_metrics,
        "baseline": baseline_metrics,
        "strongest_baseline": baseline_comparator,
        "moving_average_baseline": moving_average_metrics,
        "selected_model": "Random Forest",
        "selection_note": selection_note,
        "improvement_vs_baseline_percent": improvement,
        "all_models": results,
        "training_rows": int(len(X_train)),
        "test_rows": int(len(X_test)),
        "evaluation_samples": int(len(X_test)),
        "validation_method": "80/20 chronological holdout by date; expanding-window TimeSeriesSplit on training dates",
        "training_start": (
            frame["date"].min()
            .date()
            .isoformat()
        ),
        "training_end": (
            frame.loc[
                train_mask,
                "date"
            ].max()
            .date()
            .isoformat()
        ),
        "test_start": (
            frame.loc[
                test_mask,
                "date"
            ].min()
            .date()
            .isoformat()
        ),
        "test_end": (
            frame.loc[
                test_mask,
                "date"
            ].max()
            .date()
            .isoformat()
        ),
    }

    db.execute(
    """
    INSERT INTO ml_runs (
        model_name,
        run_type,
        metrics_json,
        artifact_path,
        created_at,
        created_by
    )
    VALUES (?, ?, ?, ?, ?, ?)
    """,
    (
        best_metrics["model"],
        "forecast",
        json.dumps(
            run_metrics,
            default=str,
        ),
        str(artifact_path),
        utcnow(),
        created_by,
    ),
)

    # Write and verify a complete artifact before atomically replacing the
    # last usable model. A failed serialization cannot corrupt forecasting.
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=artifact_dir,
            prefix="forecast_model_",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
        joblib.dump(artifact, temp_path)
        saved_artifact = joblib.load(temp_path)
        if not isinstance(saved_artifact, dict) or not {
            "pipeline", "features", "model_name", "metrics"
        }.issubset(saved_artifact):
            raise ValueError("The saved forecast model artifact is incomplete.")
        db.commit()
        os.replace(temp_path, artifact_path)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink()

    return {
        "model": best_metrics["model"],
        "best": {**best_metrics, "name": best_metrics["model"]},
        "metrics": best_metrics,
        "baseline": baseline_metrics,
        "strongest_baseline": baseline_comparator,
        "all": results,
        "all_models": results,
        "records": int(len(X_test)),
        "selected_model": "Random Forest",
        "validation_method": run_metrics["validation_method"],
        "test_start": run_metrics["test_start"],
        "test_end": run_metrics["test_end"],
        "improvement_vs_baseline_percent": improvement,
        "selection_note": selection_note,
        "artifact": str(
            artifact_path
        ),
        "training_rows": len(X_train),
        "test_rows": len(X_test),
    }

def _get_lead_time(product):
    """
    Get supplier lead time for the product.

    Lead time is stored in suppliers.lead_time_days,
    not in products.

    Falls back to 7 days only when:
    - supplier_id is NULL
    - supplier record does not exist
    - lead_time_days is NULL or invalid
    """

    try:
        supplier_id = product["supplier_id"]
    except (KeyError, IndexError, TypeError):
        return 7

    if supplier_id is None:
        return 7

    row = get_db().execute(
        """
        SELECT lead_time_days
        FROM suppliers
        WHERE id = ?
        """,
        (supplier_id,),
    ).fetchone()

    if not row:
        return 7

    try:
        value = row["lead_time_days"]
    except (KeyError, IndexError, TypeError):
        return 7

    if value is None:
        return 7

    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return 7

def _calculate_inventory_health(
    current_stock,
    incoming_stock,
    demand,
    daily_demand,
    safety_stock,
    lead_time,
    existing_reorder_level,
    days_since_last_sale=None,
    non_moving_days=90,
):
    """
    Calculate inventory health using demand rather than
    current stock vs reorder level alone.
    """

    current_stock = max(0, int(current_stock or 0))
    incoming_stock = max(0, int(incoming_stock or 0))
    inventory_position = current_stock + incoming_stock

    demand = max(0.0, float(demand or 0))

    daily_demand = max(
        0.0,
        float(daily_demand or 0),
    )

    safety_stock = max(
        0,
        int(safety_stock or 0),
    )

    lead_time = max(
        1,
        int(lead_time or 7),
    )

    existing_reorder_level = max(
        0,
        int(existing_reorder_level or 0),
    )

    # Demand expected while waiting for supplier delivery.
    lead_time_demand = daily_demand * lead_time

    # Reorder point = lead-time demand + safety stock.
    calculated_reorder_point = max(
        existing_reorder_level,
        int(np.ceil(lead_time_demand + safety_stock)),
    )

    # Expected inventory after the selected forecast horizon.
    projected_stock = inventory_position - demand

    # How many days current stock can satisfy expected demand.
    if daily_demand > 0:
        days_inventory = current_stock / daily_demand
    else:
        days_inventory = None

    # ---------------------------------------------------------
    # DEAD STOCK
    # ---------------------------------------------------------
    # Recency alone is only a review signal. Full movement classification
    # checks mapped history coverage in services.dead_stock.
    if current_stock > 0 and days_since_last_sale is not None and days_since_last_sale >= non_moving_days:
        status = "Non-moving review"
        reason = (
            f"No mapped sale is recorded for {days_since_last_sale} days. "
            "Review history coverage and seasonality in the movement analysis; "
            "this is not by itself a dead-stock finding."
        )

    # ---------------------------------------------------------
    # STOCKOUT RISK
    # ---------------------------------------------------------
    elif current_stock <= 0:
        status = "Stockout Risk"
        reason = "Current inventory is already zero."

    elif projected_stock < 0:
        status = "Stockout Risk"
        reason = (
            "Forecasted demand is higher than available inventory "
            "for the forecast period."
        )

    elif inventory_position < lead_time_demand:
        status = "Stockout Risk"
        reason = (
            "Expected demand during supplier lead time is higher "
            "than current inventory."
        )

    # ---------------------------------------------------------
    # LOW STOCK
    # ---------------------------------------------------------
    elif inventory_position < calculated_reorder_point:
        status = "Low Stock"
        reason = (
            "Current inventory is below the calculated reorder point."
        )

    # ---------------------------------------------------------
    # OVERSTOCK
    # ---------------------------------------------------------
    elif (
        daily_demand > 0
        and inventory_position
        > max(
            calculated_reorder_point * 2,
            demand + safety_stock,
        )
    ):
        status = "Overstock"
        reason = (
            "Current inventory is significantly higher than "
            "expected demand and required safety stock."
        )

    # ---------------------------------------------------------
    # HEALTHY
    # ---------------------------------------------------------
    else:
        status = "Healthy"
        reason = (
            "Current inventory is sufficient for expected demand, "
            "lead time and safety stock requirements."
        )

    # Recommended amount to replenish.
    recommended_stock = int(np.ceil(demand + safety_stock))

    reorder_quantity = max(0, int(np.ceil(recommended_stock - inventory_position)))

    return {
        "status": status,
        "reason": reason,
        "lead_time": lead_time,
        "lead_time_demand": round(
            lead_time_demand,
            2,
        ),
        "reorder_point": calculated_reorder_point,
        "projected_stock": round(
            projected_stock,
            2,
        ),
        "days_inventory": (
            round(days_inventory, 2)
            if days_inventory is not None
            else None
        ),
        "days_since_last_sale": days_since_last_sale,
        "recommended_stock": recommended_stock,
        "reorder_quantity": reorder_quantity,
        "inventory_position": inventory_position,
        "incoming_stock": incoming_stock,
    }


def forecast_product(
    product_id,
    horizon_days=30,
):
    """
    Forecast future demand for a product using the trained
    daily Product × Warehouse forecasting model.

    Forecasting is recursive:

        Historical demand
            ↓
        Day 1 prediction
            ↓
        Day 1 becomes available as future lag
            ↓
        Day 2 prediction
            ↓
        ...

    This prevents the model from requiring actual future sales.
    """

    db = get_db()

    # ---------------------------------------------------------
    # PRODUCT
    # ---------------------------------------------------------

    product = db.execute(
        """
        SELECT
            p.*,
            w.name AS warehouse_name
        FROM products p
        JOIN warehouses w
            ON w.id = p.warehouse_id
        WHERE p.id = ?
        """,
        (product_id,),
    ).fetchone()

    if not product:
        raise ValueError(
            "Product does not exist."
        )

    stock_state = db.execute("""
        SELECT COALESCE(sl.on_hand, p.current_stock, 0) AS on_hand,
               COALESCE(sl.reserved, 0) AS reserved,
               COALESCE(sl.damaged, 0) AS damaged,
               COALESCE(sl.expired, 0) AS expired,
               COALESCE(incoming.quantity, 0) AS incoming
        FROM products p
        LEFT JOIN stock_levels sl ON sl.product_id=p.id AND sl.warehouse_id=p.warehouse_id
        LEFT JOIN (
            SELECT poi.product_id, po.warehouse_id, SUM(poi.quantity) AS quantity
            FROM purchase_order_items poi JOIN purchase_orders po ON po.id=poi.purchase_order_id
            WHERE po.status='approved' GROUP BY poi.product_id, po.warehouse_id
        ) incoming ON incoming.product_id=p.id AND incoming.warehouse_id=p.warehouse_id
        WHERE p.id=?
    """, (product_id,)).fetchone()
    current_sellable_stock = max(0, stock_state["on_hand"] - stock_state["reserved"] - stock_state["damaged"] - stock_state["expired"])
    incoming_stock = max(0, int(stock_state["incoming"] or 0))

    # ---------------------------------------------------------
    # MODEL
    # ---------------------------------------------------------

    artifact = _forecast_artifact_path()

    if not artifact.exists():
        raise ValueError(
            "Train a forecast model before requesting "
            "a prediction."
        )

    model_data = _get_forecast_model(artifact)

    model = model_data["pipeline"]

    model_features = model_data.get(
        "features",
        FEATURES,
    )

    # ---------------------------------------------------------
    # HISTORICAL DAILY DEMAND
    # ---------------------------------------------------------

    history = _get_request_demand_history()

    history = history[
        (
            history["product_id"]
            == product_id
        )
        &
        (
            history["warehouse_id"]
            == product["warehouse_id"]
        )
    ].copy()

    # ---------------------------------------------------------
    # FALLBACK
    # ---------------------------------------------------------

    if history.empty:
        raise ValueError(
            "No mapped sales history exists for this product at its assigned warehouse. "
            "A cross-warehouse estimate is not substituted; map/import location history first."
        )

    history["date"] = pd.to_datetime(
        history["date"],
        errors="coerce",
    )

    history["demand"] = pd.to_numeric(
        history["demand"],
        errors="coerce",
    ).fillna(0)

    history = history.dropna(
        subset=["date"]
    )

    history = history.sort_values(
        "date"
    ).reset_index(drop=True)

    # ---------------------------------------------------------
    # START DATE
    # ---------------------------------------------------------

    last_history_date = (
        history["date"].max()
    )

    days_since_last_sale = max(
        0,
        (datetime.now().date() - last_history_date.date()).days,
    )

    forecast_start = (
        last_history_date
        + pd.Timedelta(days=1)
    )

    # ---------------------------------------------------------
    # HISTORICAL DEMAND ARRAY
    # ---------------------------------------------------------

    demand_history = [
        float(value)
        for value in history["demand"].tolist()
    ]

    # ---------------------------------------------------------
    # DEFAULT EXTERNAL FEATURES
    # ---------------------------------------------------------

    average = db.execute(
        """
        SELECT
            COALESCE(
                AVG(discount),
                0
            ) AS avg_discount,

            COALESCE(
                AVG(promotion),
                0
            ) AS promotion_rate,

            COALESCE(
                AVG(is_holiday),
                0
            ) AS holiday_rate
        FROM sales_transactions
        WHERE product_id = ?
        """,
        (product_id,),
    ).fetchone()

    avg_discount = float(
        average["avg_discount"] or 0
    )

    promotion_rate = float(
        average["promotion_rate"] or 0
    )

    holiday_rate = float(
        average["holiday_rate"] or 0
    )

    # ---------------------------------------------------------
    # CATEGORY / WAREHOUSE / SKU
    # ---------------------------------------------------------

    category = (
        product["category"]
        or ""
    )

    warehouse_name = (
        product["warehouse_name"]
        or ""
    )

    product_sku = (
        product["sku"]
        or ""
    )

    # ---------------------------------------------------------
    # RECURSIVE FORECAST
    # ---------------------------------------------------------

    predictions = []

    future_rows = []

    for step in range(
        horizon_days
    ):

        forecast_date = (
            forecast_start
            + pd.Timedelta(
                days=step
            )
        )

        # ---------------------------------------------
        # Calendar features
        # ---------------------------------------------

        day_of_week = (
            forecast_date.dayofweek
        )

        day_of_month = (
            forecast_date.day
        )

        month = (
            forecast_date.month
        )

        week_of_year = int(
            forecast_date.isocalendar().week
        )

        is_weekend = int(
            day_of_week >= 5
        )

        is_month_start = int(
            forecast_date.is_month_start
        )

        is_month_end = int(
            forecast_date.is_month_end
        )

        # ---------------------------------------------
        # Lag features
        # ---------------------------------------------

        lag_1 = (
            demand_history[-1]
            if len(demand_history) >= 1
            else 0
        )

        lag_7 = (
            demand_history[-7]
            if len(demand_history) >= 7
            else np.mean(
                demand_history
            )
        )

        lag_14 = (
            demand_history[-14]
            if len(demand_history) >= 14
            else np.mean(
                demand_history
            )
        )

        lag_28 = (
            demand_history[-28]
            if len(demand_history) >= 28
            else np.mean(
                demand_history
            )
        )

        # ---------------------------------------------
        # Rolling features
        # ---------------------------------------------

        rolling_7 = float(
            np.mean(
                demand_history[-7:]
            )
        )

        rolling_14 = float(
            np.mean(
                demand_history[-14:]
            )
        )

        rolling_28 = float(
            np.mean(
                demand_history[-28:]
            )
        )

        rolling_std_28 = float(
            np.std(
                demand_history[-28:]
            )
        )

        # ---------------------------------------------
        # Trend features
        # ---------------------------------------------

        demand_trend = (
            rolling_7
            - rolling_28
        )

        if rolling_28 != 0:

            demand_trend_pct = (
                demand_trend
                / rolling_28
            )

        else:

            demand_trend_pct = 0.0

        recent_vs_weekly = (
            lag_1
            - rolling_7
        )

        weekly_vs_monthly = (
            rolling_7
            - rolling_28
        )

        # ---------------------------------------------
        # Model input
        # ---------------------------------------------

        row = {
            "day_of_week": day_of_week,
            "day_of_month": day_of_month,
            "month": month,
            "week_of_year": week_of_year,
            "is_weekend": is_weekend,

            "is_month_start": (
                is_month_start
            ),

            "is_month_end": (
                is_month_end
            ),

            "lag_1": lag_1,
            "lag_7": lag_7,
            "lag_14": lag_14,
            "lag_28": lag_28,

            "rolling_7": rolling_7,
            "rolling_14": rolling_14,
            "rolling_28": rolling_28,

            "rolling_std_28": (
                rolling_std_28
            ),

            "demand_trend": (
                demand_trend
            ),

            "demand_trend_pct": (
                demand_trend_pct
            ),

            "recent_vs_weekly": (
                recent_vs_weekly
            ),

            "weekly_vs_monthly": (
                weekly_vs_monthly
            ),

            "avg_discount": (
                avg_discount
            ),

            "promotion_rate": (
                promotion_rate
            ),

            "holiday_rate": (
                holiday_rate
            ),

            "category": category,

            "warehouse": (
                warehouse_name
            ),

            "product_sku": (
                product_sku
            ),
        }

        future_rows.append(
            row
        )

        # ---------------------------------------------
        # Predict one day
        # ---------------------------------------------

        model_input = pd.DataFrame(
            [row]
        )

        model_input = model_input[
            model_features
        ]

        prediction = float(
            model.predict(
                model_input
            )[0]
        )

        prediction = max(
            0.0,
            prediction,
        )

        predictions.append(
            prediction
        )

        # ---------------------------------------------
        # Feed prediction back into history
        # ---------------------------------------------

        demand_history.append(
            prediction
        )

    # ---------------------------------------------------------
    # TOTAL FORECAST
    # ---------------------------------------------------------

    daily = np.asarray(
        predictions,
        dtype=float,
    )

    demand = float(
        daily.sum()
    )

    daily_demand = (
        demand
        / max(
            1,
            horizon_days,
        )
    )

    # ---------------------------------------------------------
    # FORECAST VARIABILITY
    # ---------------------------------------------------------

    lead_time = _get_lead_time(product)
    historical_daily_std = float(np.std(history["demand"].to_numpy(dtype=float)))
    safety = int(np.ceil(1.65 * historical_daily_std * np.sqrt(lead_time)))

    # Existing database safety stock
    try:

        database_safety_stock = int(
            product["safety_stock"]
            or 0
        )

    except (
        KeyError,
        TypeError,
        ValueError,
    ):

        database_safety_stock = 0

    safety = max(
        safety,
        database_safety_stock,
    )

    # ---------------------------------------------------------
    # INVENTORY HEALTH
    # ---------------------------------------------------------

    health = _calculate_inventory_health(
        current_stock=current_sellable_stock,
        incoming_stock=incoming_stock,

        demand=demand,

        daily_demand=daily_demand,

        safety_stock=safety,

        lead_time=lead_time,

        existing_reorder_level=product[
            "reorder_level"
        ],
        days_since_last_sale=days_since_last_sale,
        non_moving_days=max(
            1,
            int(current_app.config.get("NON_MOVING_DAYS", 90)),
        ),
    )

    # ---------------------------------------------------------
    # SIMPLE FORECAST STABILITY INDICATOR
    # ---------------------------------------------------------

    confidence = None

    # ---------------------------------------------------------
    # RESULT
    # ---------------------------------------------------------

    return {
        "product": dict(
            product
        ),

        "horizon": horizon_days,

        "forecast_start": (
            forecast_start
            .date()
            .isoformat()
        ),

        "forecast_end": (
            (
                forecast_start
                + pd.Timedelta(
                    days=horizon_days - 1
                )
            )
            .date()
            .isoformat()
        ),

        "demand": round(
            demand
        ),

        "daily": round(
            daily_demand,
            2,
        ),

        "safety_stock": safety,

        "recommended_stock": health[
            "recommended_stock"
        ],

        "reorder_quantity": health[
            "reorder_quantity"
        ],

        "reorder_point": health[
            "reorder_point"
        ],

        "lead_time": health[
            "lead_time"
        ],

        "lead_time_demand": health[
            "lead_time_demand"
        ],

        "projected_stock": health[
            "projected_stock"
        ],

        "days_inventory": health[
            "days_inventory"
        ],

        "days_since_last_sale": health[
            "days_since_last_sale"
        ],

        "risk": health[
            "status"
        ],

        "risk_reason": health[
            "reason"
        ],

        "confidence": confidence,
        "confidence_method": "Not estimated; no calibrated prediction interval is available.",
        "current_stock": current_sellable_stock,
        "incoming_stock": incoming_stock,
        "inventory_position": health["inventory_position"],
        "safety_stock_method": f"max(ceil(1.65 × historical daily demand standard deviation × sqrt({lead_time}-day lead time)), configured product buffer {database_safety_stock}); lead-time variability unavailable",

        "daily_forecast": [
            round(
                float(value),
                2,
            )
            for value in daily
        ],
    }


def _recursive_feature_row(
    demand_history,
    forecast_date,
    avg_discount,
    promotion_rate,
    holiday_rate,
    category,
    warehouse_name,
    product_sku,
):
    """Build the same one-day model row used by forecast_product."""
    day_of_week = forecast_date.dayofweek
    rolling_7 = float(np.mean(demand_history[-7:]))
    rolling_14 = float(np.mean(demand_history[-14:]))
    rolling_28 = float(np.mean(demand_history[-28:]))
    lag_7 = demand_history[-7] if len(demand_history) >= 7 else np.mean(demand_history)
    lag_14 = demand_history[-14] if len(demand_history) >= 14 else np.mean(demand_history)
    lag_28 = demand_history[-28] if len(demand_history) >= 28 else np.mean(demand_history)
    demand_trend = rolling_7 - rolling_28

    return {
        "day_of_week": day_of_week,
        "day_of_month": forecast_date.day,
        "month": forecast_date.month,
        "week_of_year": int(forecast_date.isocalendar().week),
        "is_weekend": int(day_of_week >= 5),
        "is_month_start": int(forecast_date.is_month_start),
        "is_month_end": int(forecast_date.is_month_end),
        "lag_1": demand_history[-1] if demand_history else 0,
        "lag_7": lag_7,
        "lag_14": lag_14,
        "lag_28": lag_28,
        "rolling_7": rolling_7,
        "rolling_14": rolling_14,
        "rolling_28": rolling_28,
        "rolling_std_28": float(np.std(demand_history[-28:])),
        "demand_trend": demand_trend,
        "demand_trend_pct": demand_trend / rolling_28 if rolling_28 != 0 else 0.0,
        "recent_vs_weekly": (demand_history[-1] if demand_history else 0) - rolling_7,
        "weekly_vs_monthly": rolling_7 - rolling_28,
        "avg_discount": avg_discount,
        "promotion_rate": promotion_rate,
        "holiday_rate": holiday_rate,
        "category": category,
        "warehouse": warehouse_name,
        "product_sku": product_sku,
    }


def forecast_products(products, horizon_days=30):
    """Forecast many products with the same recursive inputs in batches.

    Every product still receives a day-by-day recursive prediction. Batching
    only combines products at the same forecast step, avoiding repeated model
    setup for a single row without changing forecast features or rules.
    Returns a product-id mapping; individual errors are retained for the
    dashboard's existing per-product error handling.
    """
    if not products:
        return {}

    db = get_db()
    product_rows = [dict(product) for product in products]
    product_ids = [product["id"] for product in product_rows]
    forecast_map = {}

    artifact = _forecast_artifact_path()
    if not artifact.exists():
        error = ValueError("Train a forecast model before requesting a prediction.")
        return {product_id: error for product_id in product_ids}

    try:
        model_data = _get_forecast_model(artifact)
        model = model_data["pipeline"]
        model_features = model_data.get("features", FEATURES)
        demand = _get_request_demand_history()

        placeholders = ",".join("?" for _ in product_ids)
        averages = {
            row["product_id"]: row
            for row in db.execute(
                f"""SELECT product_id, COALESCE(AVG(discount), 0) AS avg_discount,
                    COALESCE(AVG(promotion), 0) AS promotion_rate,
                    COALESCE(AVG(is_holiday), 0) AS holiday_rate
                    FROM sales_transactions WHERE product_id IN ({placeholders})
                    GROUP BY product_id""",
                product_ids,
            ).fetchall()
        }
        inventory_states = {
            row["id"]: dict(row)
            for row in db.execute(
                f"""SELECT p.id, COALESCE(sl.on_hand,p.current_stock,0) AS on_hand,
                           COALESCE(sl.reserved,0) AS reserved,
                           COALESCE(sl.damaged,0) AS damaged,
                           COALESCE(sl.expired,0) AS expired,
                           COALESCE(incoming.quantity,0) AS incoming
                    FROM products p
                    LEFT JOIN stock_levels sl ON sl.product_id=p.id AND sl.warehouse_id=p.warehouse_id
                    LEFT JOIN (
                        SELECT poi.product_id, po.warehouse_id, SUM(poi.quantity) AS quantity
                        FROM purchase_order_items poi JOIN purchase_orders po ON po.id=poi.purchase_order_id
                        WHERE po.status='approved' GROUP BY poi.product_id, po.warehouse_id
                    ) incoming ON incoming.product_id=p.id AND incoming.warehouse_id=p.warehouse_id
                    WHERE p.id IN ({placeholders})""",
                product_ids,
            ).fetchall()
        }

        contexts = []
        for product in product_rows:
            product_id = product["id"]
            try:
                history = demand[
                    (demand["product_id"] == product_id)
                    & (demand["warehouse_id"] == product["warehouse_id"])
                ].copy()
                if history.empty:
                    raise ValueError(
                        "No mapped sales history exists for this product at its assigned warehouse. "
                        "A cross-warehouse estimate is not substituted; map/import location history first."
                    )

                history["date"] = pd.to_datetime(history["date"], errors="coerce")
                history["demand"] = pd.to_numeric(
                    history["demand"], errors="coerce"
                ).fillna(0)
                history = history.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
                if history.empty:
                    raise ValueError(
                        "No dated sales history found for this product. "
                        "Import mapped sales data before forecasting."
                    )

                last_history_date = history["date"].max()
                averages_row = averages.get(product_id)
                state = inventory_states.get(product_id, {})
                current_sellable = max(0, int(state.get("on_hand", product.get("current_stock", 0)) or 0)
                                       - int(state.get("reserved", 0) or 0)
                                       - int(state.get("damaged", 0) or 0)
                                       - int(state.get("expired", 0) or 0))
                contexts.append({
                    "product": product,
                    "history": [float(value) for value in history["demand"].tolist()],
                    "start": last_history_date + pd.Timedelta(days=1),
                    "days_since_last_sale": max(
                        0, (datetime.now().date() - last_history_date.date()).days
                    ),
                    "avg_discount": float(averages_row["avg_discount"] or 0) if averages_row else 0.0,
                    "promotion_rate": float(averages_row["promotion_rate"] or 0) if averages_row else 0.0,
                    "holiday_rate": float(averages_row["holiday_rate"] or 0) if averages_row else 0.0,
                    "current_stock": current_sellable,
                    "incoming_stock": max(0, int(state.get("incoming", 0) or 0)),
                    "historical_daily_std": float(np.std(history["demand"].to_numpy(dtype=float))),
                    "predictions": [],
                })
            except Exception as exc:
                forecast_map[product_id] = exc

        for step in range(horizon_days):
            active_contexts = []
            rows = []
            for context in contexts:
                product = context["product"]
                forecast_date = context["start"] + pd.Timedelta(days=step)
                rows.append(_recursive_feature_row(
                    context["history"], forecast_date,
                    context["avg_discount"], context["promotion_rate"],
                    context["holiday_rate"], product.get("category") or "",
                    product.get("warehouse_name") or "", product.get("sku") or "",
                ))
                active_contexts.append(context)

            if not rows:
                continue
            model_input = pd.DataFrame(rows)[model_features]
            predictions = model.predict(model_input)
            for context, prediction in zip(active_contexts, predictions):
                prediction = max(0.0, float(prediction))
                context["history"].append(prediction)
                context["predictions"].append(prediction)

        for context in contexts:
            product = context["product"]
            product_id = product["id"]
            daily = np.asarray(context["predictions"], dtype=float)
            demand_total = float(daily.sum())
            daily_demand = demand_total / max(1, horizon_days)
            lead_time = _get_lead_time(product)
            safety = max(int(np.ceil(1.65 * context["historical_daily_std"] * np.sqrt(lead_time))),
                         int(product.get("safety_stock") or 0))
            health = _calculate_inventory_health(
                current_stock=context["current_stock"],
                incoming_stock=context["incoming_stock"],
                demand=demand_total,
                daily_demand=daily_demand,
                safety_stock=safety,
                lead_time=lead_time,
                existing_reorder_level=product.get("reorder_level"),
                days_since_last_sale=context["days_since_last_sale"],
                non_moving_days=max(1, int(current_app.config.get("NON_MOVING_DAYS", 90))),
            )
            forecast_start = context["start"]
            forecast_map[product_id] = {
                "product": product,
                "horizon": horizon_days,
                "forecast_start": forecast_start.date().isoformat(),
                "forecast_end": (forecast_start + pd.Timedelta(days=horizon_days - 1)).date().isoformat(),
                "demand": round(demand_total),
                "daily": round(daily_demand, 2),
                "current_stock": context["current_stock"],
                "incoming_stock": context["incoming_stock"],
                "inventory_position": health["inventory_position"],
                "safety_stock": safety,
                "safety_stock_method": f"max(ceil(1.65 × historical daily demand standard deviation × sqrt({lead_time}-day lead time)), configured product buffer {int(product.get('safety_stock') or 0)}); lead-time variability unavailable",
                "recommended_stock": health["recommended_stock"],
                "reorder_quantity": health["reorder_quantity"],
                "reorder_point": health["reorder_point"],
                "lead_time": health["lead_time"],
                "lead_time_demand": health["lead_time_demand"],
                "projected_stock": health["projected_stock"],
                "days_inventory": health["days_inventory"],
                "days_since_last_sale": context["days_since_last_sale"],
                "risk": health["status"],
                "risk_reason": health["reason"],
                "confidence": None,
                "confidence_method": "Not estimated; no calibrated prediction interval is available.",
                "daily_forecast": [round(float(value), 2) for value in daily],
            }
    except Exception:
        # Preserve the established per-product behavior if a batch operation
        # cannot be handled by this model artifact or its input schema.
        for product_id in product_ids:
            try:
                forecast_map[product_id] = forecast_product(
                    product_id=product_id,
                    horizon_days=horizon_days,
                )
            except Exception as exc:
                forecast_map[product_id] = exc

    return forecast_map
