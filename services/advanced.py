"""Validated analytical runners for the Advanced Analysis page."""

import json
import math

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score
from sklearn.model_selection import train_test_split
from sklearn.naive_bayes import GaussianNB
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from database import get_db, utcnow


def _load_sales_transactions():
    """Load and normalize only the source columns used by these analyses."""
    rows = get_db().execute(
        """
        SELECT invoice, product_sku, product_name, quantity,
               returned_quantity, unit_price, discount, promotion,
               is_holiday, customer_rating
        FROM sales_transactions
        """
    ).fetchall()
    if not rows:
        raise ValueError(
            "No imported sales data is available. Import operational sales data first."
        )

    frame = pd.DataFrame([dict(row) for row in rows])
    required = {
        "invoice", "product_sku", "product_name", "quantity",
        "returned_quantity", "unit_price", "discount", "promotion",
        "is_holiday", "customer_rating",
    }
    missing = sorted(required.difference(frame.columns))
    if missing:
        raise ValueError(
            "Imported sales data is missing required columns: " + ", ".join(missing)
        )

    for column in (
        "quantity", "returned_quantity", "unit_price", "discount",
        "promotion", "is_holiday", "customer_rating",
    ):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.replace([np.inf, -np.inf], np.nan)
    frame = frame.dropna(subset=["quantity", "returned_quantity", "unit_price"])
    frame = frame[(frame.quantity > 0) & (frame.unit_price >= 0)]
    if frame.empty:
        raise ValueError(
            "Imported sales data has no usable rows. Check quantity and unit price values."
        )

    frame["target_demand"] = (
        frame.quantity - frame.returned_quantity
    ).clip(lower=0)
    for column in ("discount", "promotion", "is_holiday"):
        frame[column] = frame[column].fillna(0)
    frame["customer_rating"] = frame["customer_rating"].fillna(
        frame["customer_rating"].median()
    ).fillna(0)
    for column in ("invoice", "product_sku", "product_name"):
        frame[column] = frame[column].fillna("").astype(str).str.strip()
    return frame


def _record_run(run_type, model_name, result, created_by):
    get_db().execute(
        """INSERT INTO ml_runs
           (run_type, model_name, metrics_json, created_at, created_by)
           VALUES (?, ?, ?, ?, ?)""",
        (run_type, model_name, json.dumps(result), utcnow(), created_by),
    )
    get_db().commit()


def run_segmentation(created_by=None):
    frame = _load_sales_transactions()
    frame = frame[(frame.product_sku != "") & (frame.product_name != "")]
    grouped = frame.groupby(
        ["product_sku", "product_name"], as_index=False
    ).agg(
        demand=("target_demand", "sum"),
        revenue=("unit_price", "mean"),
        discount=("discount", "mean"),
    )
    if len(grouped) < 3:
        raise ValueError(
            "K-Means segmentation needs at least three distinct products with valid sales."
        )

    feature_columns = ["demand", "revenue", "discount"]
    features = grouped[feature_columns].replace([np.inf, -np.inf], np.nan)
    features = features.fillna(features.median()).fillna(0)
    unique_feature_count = len(features.drop_duplicates())
    if unique_feature_count < 2:
        raise ValueError(
            "K-Means segmentation needs variation in demand, price, or discount."
        )
    cluster_count = min(4, len(grouped), unique_feature_count)
    scaled = StandardScaler().fit_transform(features)
    grouped["cluster"] = KMeans(
        n_clusters=cluster_count, random_state=42, n_init=15
    ).fit_predict(scaled)

    summaries = grouped.groupby("cluster").agg(
        demand=("demand", "mean"), price=("revenue", "mean")
    )
    demand_midpoint = summaries.demand.median()
    price_midpoint = summaries.price.median()
    labels = {
        int(cluster): (
            ("High Demand" if row.demand >= demand_midpoint else "Low Demand")
            + (" Premium" if row.price >= price_midpoint else " Budget")
        )
        for cluster, row in summaries.iterrows()
    }
    grouped["segment"] = grouped.cluster.map(labels)
    result = grouped.drop(columns="cluster").to_dict("records")
    _record_run("segmentation", "K-Means", result, created_by)
    return result


def run_classification(created_by=None):
    frame = _load_sales_transactions()
    if len(frame) < 15:
        raise ValueError(
            "Demand classification needs at least 15 usable sales records."
        )

    # The source dataset has no target label. Create low, medium, and high
    # demand bands from observed demand, then evaluate models on held-out rows.
    ranked = frame.target_demand.rank(method="first")
    labels = pd.qcut(ranked, q=3, labels=["Low", "Medium", "High"])
    if labels.value_counts().min() < 2:
        raise ValueError(
            "Demand classification needs at least two records in each demand band."
        )

    feature_columns = [
        "unit_price", "discount", "promotion", "is_holiday", "customer_rating"
    ]
    features = frame[feature_columns].replace([np.inf, -np.inf], np.nan)
    features = features.fillna(features.median()).fillna(0)
    try:
        x_train, x_test, y_train, y_test = train_test_split(
            features,
            labels,
            test_size=0.25,
            random_state=42,
            stratify=labels,
        )
    except ValueError as error:
        raise ValueError(
            "There are not enough examples in each demand band to evaluate classification."
        ) from error

    models = {
        "Decision Tree": DecisionTreeClassifier(random_state=42),
        "Random Forest": RandomForestClassifier(
            n_estimators=200, random_state=42
        ),
        "Naive Bayes": GaussianNB(),
    }
    result = []
    for name, model in models.items():
        model.fit(x_train, y_train)
        result.append(
            {
                "name": name,
                "accuracy": round(
                    float(accuracy_score(y_test, model.predict(x_test))) * 100, 2
                ),
            }
        )
    best_model = max(result, key=lambda item: item["accuracy"])["name"]
    _record_run("classification", best_model, result, created_by)
    return result


def run_association(created_by=None):
    frame = _load_sales_transactions()
    frame = frame[(frame.invoice != "") & (frame.product_name != "")]
    if frame.invoice.nunique() < 2:
        raise ValueError(
            "Apriori market basket analysis needs at least two invoices with products."
        )
    if frame.product_name.nunique() < 2:
        raise ValueError(
            "Apriori market basket analysis needs at least two distinct products."
        )
    basket = pd.crosstab(frame.invoice, frame.product_name).astype(bool)
    if basket.shape[0] < 2:
        raise ValueError("Apriori needs at least two non-empty transaction baskets.")

    try:
        from mlxtend.frequent_patterns import apriori, association_rules
    except ImportError as error:
        raise ValueError(
            "Apriori is unavailable because mlxtend is not installed. "
            "Install it with: python -m pip install mlxtend"
        ) from error

    try:
        frequent = apriori(
            basket, min_support=0.02, use_colnames=True, max_len=3
        )
        if frequent.empty or not frequent.itemsets.map(len).ge(2).any():
            raise ValueError(
                "No frequent multi-product baskets were found. Each invoice must contain "
                "at least two products that recur often enough in the imported data."
            )
        rules = association_rules(
            frequent,
            num_itemsets=len(basket),
            metric="lift",
            min_threshold=1.0,
        )
    except ValueError:
        raise
    except (KeyError, TypeError) as error:
        raise ValueError(
            f"Apriori could not process the imported transaction baskets: {error}"
        ) from error

    if rules.empty:
        raise ValueError(
            "Frequent product pairs were found, but none produced a recommendation rule."
        )
    rules = rules.sort_values("confidence", ascending=False).head(20)
    result = [
        {
            "antecedent": ", ".join(sorted(left)),
            "consequent": ", ".join(sorted(right)),
            "support": round(float(support) * 100, 2),
            "confidence": round(float(confidence) * 100, 2),
            "lift": round(float(lift), 2),
        }
        for left, right, support, confidence, lift in zip(
            rules.antecedents,
            rules.consequents,
            rules.support,
            rules.confidence,
            rules.lift,
        )
    ]
    _record_run("association", "Apriori", result, created_by)
    return result


def run_q_learning(created_by=None, episodes=300):
    frame = _load_sales_transactions()
    try:
        episodes = int(episodes)
    except (TypeError, ValueError) as error:
        raise ValueError("Q-learning episodes must be a positive integer.") from error
    if episodes < 1:
        raise ValueError("Q-learning episodes must be a positive integer.")

    observed_demand = frame.target_demand.to_numpy(dtype=float)
    observed_demand = observed_demand[np.isfinite(observed_demand)]
    observed_demand = observed_demand[observed_demand > 0]
    if observed_demand.size < 3:
        raise ValueError(
            "Q-learning needs at least three imported sales records with positive demand."
        )
    demand_cutoffs = np.quantile(observed_demand, [1 / 3, 2 / 3])
    demand_levels = np.digitize(observed_demand, demand_cutoffs).astype(int)

    q_values = np.zeros((3, 3), dtype=float)
    rewards = []
    rng = np.random.default_rng(42)
    for _ in range(episodes):
        stock = int(rng.integers(0, 3))
        total_reward = 0.0
        for _ in range(30):
            action = int(np.argmax(q_values[stock] + rng.random(3) * 0.15))
            demand = int(rng.choice(demand_levels))
            next_stock = max(
                0,
                min(
                    2,
                    stock
                    + (1 if action == 0 else -1 if action == 1 else 0)
                    - demand // 2,
                ),
            )
            reward = 8 if next_stock == 1 else -10 if next_stock == 0 else -3
            q_values[stock, action] += 0.15 * (
                reward + 0.9 * q_values[next_stock].max() - q_values[stock, action]
            )
            stock = next_stock
            total_reward += reward
        rewards.append(float(total_reward))

    actions = ["Increase stock", "Decrease stock", "Keep inventory"]
    result = {
        "policy": [actions[int(action)] for action in q_values.argmax(axis=1)],
        "rewards": rewards,
    }
    if not all(math.isfinite(value) for value in rewards):
        raise ValueError("Q-learning produced invalid rewards from the imported data.")
    _record_run("q_learning", "Q-Learning", result, created_by)
    return result
