# Forecasting Methodology

## Validation policy

The trainer uses an 80/20 chronological holdout split by unique date and expanding-window `TimeSeriesSplit` folds on unique training dates. Every compared model uses the same training and validation windows, target, features, and horizon. Records from a single date cannot cross fold boundaries. Random Forest remains the selected production model by policy; benchmark scores do not automatically change it.

## Dataset and features

1. Build the daily demand series at product + warehouse + date grain from mapped sales transactions.
2. Aggregate quantities, subtract returns, and fill missing days only inside each observed product/location history. Unmapped transactions and stockout censoring remain data limitations.
3. Generate calendar, lag, rolling, trend, and business features using data available at prediction time. Lag and rolling features use prior days only.
4. Forecast recursively by day so predicted future demand becomes the next day's lag input.

## Comparison and metrics

1. Compare weekly seasonal-naive and 7-day moving-average baselines with supported regression/tree models on the same holdout.
2. Report MAE, RMSE, WAPE, signed bias, R², grouped-date CV MAE, and measured fitting duration for trained models.
3. WAPE and bias are undefined when total actual demand is zero; they are stored as unavailable. R² is supplementary, may be negative, and is unavailable for constant actual values.
4. Persist model name, evaluation sample count and period, validation method, per-model metrics, selected production status, and artifact path in `ml_runs`.
5. Do not present a confidence score without a calibrated interval method. No calibrated forecast interval is currently implemented.

## Inventory policy

- Target stock = `ceil(forecast demand over selected horizon + safety stock)`.
- Lead-time demand = expected daily demand × supplier lead time.
- Safety stock uses `max(ceil(1.65 × historical daily standard deviation × sqrt(lead-time days)), configured product buffer)`. This assumes a normal approximation and stable daily demand; lead-time variability is not modeled.
- Reorder point = `max(configured reorder level, ceil(lead-time demand + safety stock))`.
- Inventory position = sellable on-hand + approved incoming purchase-order quantity.
- Replenishment = `max(0, target stock - inventory position)`.
