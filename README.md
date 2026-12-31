# AI Retail Intelligence Platform

An enterprise-oriented inventory operations platform that progresses from reliable stock data to demand forecasting and AI-supported replenishment decisions. This repository currently contains the completed **Phase 1** foundation specified in the project brief.

## Included capabilities

- Professional responsive Bootstrap 5 landing page and authenticated application shell
- SQLite schema with users, warehouses, suppliers, products, and inventory movement audit records
- Secure account registration, login, logout, session protection, password hashing, and CSRF protection
- Role field (`admin`, `manager`, `analyst`) ready for policy expansion
- Inventory product create, read, update, and archive operations
- Stock receipt, sale/dispatch, and adjustment workflow with negative-stock prevention
- Search and stock-health filtering
- Live dashboard calculations for inventory value, product count, low-stock exposure, warehouse utilization, category value, and recent movements
- Purchase-cost inventory valuation using sellable stock across warehouse locations
- Warehouse transfer reservations, dispatch, receipt, cancellation, and stock-movement audit records
- Evidence-based inventory movement review with mapped-history and sales-mapping warnings
- Dark-mode preference and responsive mobile navigation
- Validated CSV ingestion for 10,000+ row Kaggle retail datasets
- Daily demand forecasting with leakage-safe date-grouped expanding-window comparison and a persistent Random Forest production model
- Forecast horizon target stock, supplier lead-time reorder point, incoming-PO-aware inventory position, safety-stock buffer, and explicit uncertainty limitation
- Revenue analytics, ABC and velocity analysis, category and monthly trend charts
- CSV, Excel, and PDF operational report exports
- K-Means segmentation, Decision Tree/Random Forest/Naive Bayes comparison, Apriori association rules, and Q-learning stock-policy simulation

No artificial product records are added: the dashboard is calculated entirely from operational data entered by a user. A Primary Warehouse and Unassigned Supplier are created only as required reference records so that inventory can be entered immediately.

## Architecture

```text
inventory_ai/
├── app.py                 # Flask app factory, routes, authorization boundaries
├── database.py            # SQLite schema, initialization, indexes, data helpers
├── forms.py               # CSRF-protected WTForms validation
├── models.py              # Authenticated-user model
├── config.py              # Environment-driven application settings
├── wsgi.py                # Production WSGI entry point
├── templates/             # Jinja templates: landing, auth, dashboard, inventory
├── static/                # Bootstrap extension CSS and interaction JS
├── dataset/               # Phase 2 source data location
├── models/                # Phase 2 serialized model location
├── reports/               # Phase 4 generated reports location
└── uploads/               # Controlled import location
```

## Installation

Prerequisite: Python 3.11 or newer.

```bash
git clone <repository-url>
cd inventory_ai
python -m venv .venv
```

Activate the virtual environment:

```bash
# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# macOS / Linux
source .venv/bin/activate
```

```bash
pip install -r requirements.txt
copy .env.example .env  # Windows; use cp on macOS/Linux
```

Windows PowerShell start command (run from the project root after activating `.venv`):

```powershell
$env:DATABASE_PATH = Join-Path (Get-Location) 'instance\inventory_ai.db'
if (-not $env:SECRET_KEY) { $env:SECRET_KEY = (& python -c "import secrets; print(secrets.token_urlsafe(48))") }
python -m flask --app wsgi:app run --host 127.0.0.1 --port 5000
```

The key above is for local development; set a stable random `SECRET_KEY` in `.env` for a persistent installation. Open `http://127.0.0.1:5000`. You can create a manager account through the UI. To bootstrap an administrator, set `ADMIN_EMAIL` and `ADMIN_PASSWORD` in `.env` before first startup.

## Data model and operational rules

`products` belongs to one warehouse and can optionally reference a supplier. `inventory_movements` is append-only in the application workflow and stores every opening balance, receipt, sale/dispatch, and adjustment. The product stock balance is updated transactionally only after the application confirms the resulting stock is not negative. Archived products are hidden from active views while their history remains retained.

Database constraints enforce unique SKU, non-negative pricing and stock, valid movement types, and valid user roles. Indexed columns support warehouse lookup, category analysis, reorder-risk queries, and product movement history.

## Production deployment

The included `wsgi.py` exposes `app` for a WSGI platform. For deployment, set:

- `SECRET_KEY` to a long unique secret
- `DATABASE_PATH` to a persistent, writable path
- `ADMIN_EMAIL` and `ADMIN_PASSWORD` only for controlled first-time administrator bootstrap
- `FLASK_DEBUG=false`

SQLite is suitable for a single-instance deployment and local operation. For a horizontally scaled production installation, Phase 5 deployment work will migrate the data access layer to a managed relational database without changing business workflows.

## ML workflow

1. Download a supported Kaggle retail dataset and upload a CSV with at least 10,000 valid records.
2. Use **Forecasting** to compare seasonal-naive and moving-average baselines with Linear Regression, Decision Tree, Random Forest, Extra Trees, Gradient Boosting, and XGBoost when installed. Results use a shared chronological holdout plus date-grouped expanding-window folds. Random Forest remains the selected production model; alternatives are reported without automatically changing it.
3. Select a product and planning horizon to receive demand, stock, safety-stock, and reorder recommendations.
4. Explore analytics, advanced algorithms, and management exports from the side navigation.

## Tests

```bash
python -m unittest discover -s tests
```

## Current verification status

Verification for this project snapshot: `python -m unittest discover -s tests -v` passes 24 tests. Authenticated route smoke checks also passed against a temporary clone of the configured database; the live database was not used by the smoke test. See `PROJECT_AUDIT.md` for the verified data snapshot, model metrics, and remaining limitations.
