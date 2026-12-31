import json
import os
from urllib.parse import urlsplit
from datetime import date

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from flask_login import (
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_wtf.csrf import CSRFError, CSRFProtect, generate_csrf
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from database import close_db, get_db, init_db, utcnow
from forms import (
    DeleteForm,
    LoginForm,
    MovementForm,
    ProductForm,
    RegistrationForm,
    TransferForm,
    WarehouseForm,
)
from models import User
from forms import SalesImportForm

from services.analytics import dashboard_analytics, inventory_segments
from services.advanced import (
    run_association,
    run_classification,
    run_q_learning,
    run_segmentation,
)
from services.forecasting import forecast_product, forecast_products, model_selection_summary, train_forecast_model
from services.importer import import_sales_csv
from services.reports import csv_report, excel_report, pdf_report
from services.decision_engine import decide_inventory_action
from services.inventory import dashboard_inventory_metrics, inventory_listing_counts
from services.dead_stock import analyze_inventory_movement


load_dotenv()

login_manager = LoginManager()
csrf = CSRFProtect()
login_manager.login_view = "login"
login_manager.login_message_category = "warning"


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", app.config.get("SECRET_KEY"))
    if (not app.config.get("SECRET_KEY") or len(app.config["SECRET_KEY"]) < 32
            or app.config["SECRET_KEY"] == "replace-with-a-long-random-value"):
        if os.environ.get("FLASK_DEBUG", "false").lower() == "true":
            app.config["SECRET_KEY"] = os.urandom(32)
        else:
            raise RuntimeError("Set a random SECRET_KEY of at least 32 characters before starting RetailIQ.")

    app.config["DATABASE"] = os.environ.get(
        "DATABASE_PATH",
        app.config["DATABASE"],
    )
    app.config["ADMIN_EMAIL"] = os.environ.get("ADMIN_EMAIL")
    app.config["ADMIN_PASSWORD"] = os.environ.get("ADMIN_PASSWORD")

    app.teardown_appcontext(close_db)
    login_manager.init_app(app)
    csrf.init_app(app)

    @app.errorhandler(CSRFError)
    def handle_csrf_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error="Your session token is invalid or expired. Reload and try again."), 400
        return error.description, 400

    @app.context_processor
    def inject_utilities():
        return {
            "today": date.today(),
            "delete_form": DeleteForm(),
                "csrf_token": generate_csrf,
        }

    @app.template_filter("currency")
    def currency(value):
        return f"₹{float(value or 0):,.2f}"

    @app.template_filter("date_only")
    def date_only(value):
        return value[:10] if value else "—"

    def service_health():
        database_status = "ok"

        try:
            get_db().execute("SELECT 1").fetchone()
        except Exception:
            database_status = "unavailable"

        model_artifact = os.path.join(
            app.root_path,
            "models",
            "forecast_model.joblib",
        )

        ml_status = (
            "ready"
            if os.path.exists(model_artifact)
            else "not_ready"
        )

        healthy = database_status == "ok"

        return {
            "status": "ok" if healthy else "degraded",
            "database": database_status,
            "ml_service": ml_status,
            "version": app.config["APP_VERSION"],
            "timestamp": utcnow(),
        }, healthy

    @app.get("/health")
    def health():
        payload, healthy = service_health()
        return jsonify(payload), 200 if healthy else 503

    @app.get("/readiness")
    def readiness():
        payload, healthy = service_health()
        return jsonify(payload), 200 if healthy else 503

    @app.get("/")
    def landing():
        return render_template("landing.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        form = RegistrationForm()

        if form.validate_on_submit():
            db = get_db()

            email = form.email.data.strip().lower()

            existing = db.execute(
                "SELECT id FROM users WHERE email = ?",
                (email,),
            ).fetchone()

            if existing:
                form.email.errors.append(
                    "An account with this email already exists."
                )
            else:
                db.execute(
                    """
                    INSERT INTO users
                    (
                        full_name,
                        email,
                        password_hash,
                        role,
                        created_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        form.full_name.data.strip(),
                        email,
                        generate_password_hash(form.password.data),
                        "manager",
                        utcnow(),
                    ),
                )

                db.commit()

                flash(
                    "Your account is ready. Please sign in.",
                    "success",
                )

                return redirect(url_for("login"))

        return render_template(
            "auth/register.html",
            form=form,
        )

    # ---------------------------------------------------------
    # LOGIN
    # ---------------------------------------------------------

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        form = LoginForm()

        if form.validate_on_submit():
            db = get_db()

            row = db.execute(
                "SELECT * FROM users WHERE email = ?",
                (form.email.data.strip().lower(),),
            ).fetchone()

            if row and row["is_active"] and check_password_hash(
                row["password_hash"],
                form.password.data,
            ):
                user = User(row)

                login_user(
                    user,
                    remember=form.remember.data,
                )

                db.execute(
                    """
                    UPDATE users
                    SET last_login_at = ?
                    WHERE id = ?
                    """,
                    (
                        utcnow(),
                        user.id,
                    ),
                )

                db.commit()

                next_url = request.args.get("next", "")
                parsed_next = urlsplit(next_url)
                if parsed_next.scheme or parsed_next.netloc or not next_url.startswith("/") or next_url.startswith("//"):
                    next_url = url_for("dashboard")
                return redirect(next_url or url_for("dashboard"))

            flash(
                "Invalid email or password.",
                "danger",
            )

        return render_template(
            "auth/login.html",
            form=form,
        )

    # ---------------------------------------------------------
    # LOGOUT
    # ---------------------------------------------------------

    @app.post("/logout")
    @login_required
    def logout():
        logout_user()
        flash("You have been logged out.", "success")
        return redirect(url_for("login"))

    @app.get("/copilot")
    @login_required
    def copilot():
        messages = get_db().execute(
            "SELECT role, content, created_at FROM copilot_messages WHERE user_id = ? ORDER BY id DESC LIMIT 100",
            (current_user.id,),
        ).fetchall()
        return render_template("copilot.html", messages=list(reversed(messages)))

    @app.post("/api/copilot/messages")
    @login_required
    def copilot_message():
        payload = request.get_json(silent=True)
        message = payload.get("message", "") if isinstance(payload, dict) else ""
        if not isinstance(message, str) or not message.strip():
            return jsonify(error="Enter a message to continue."), 400
        message = message.strip()
        if len(message) > 1000:
            return jsonify(error="Messages must be 1,000 characters or fewer."), 400
        db = get_db()
        try:
            answer = answer_inventory_question(db, message)
            now = utcnow()
            db.execute("INSERT INTO copilot_messages(user_id, role, content, created_at) VALUES (?, 'user', ?, ?)", (current_user.id, message, now))
            db.execute("INSERT INTO copilot_messages(user_id, role, content, created_at) VALUES (?, 'assistant', ?, ?)", (current_user.id, answer, now))
            db.commit()
        except Exception:
            db.rollback()
            app.logger.exception("Copilot request failed")
            return jsonify(error="RetailIQ could not answer just now. Please try again."), 500
        return jsonify(message=answer, provider="rule_based", disclosed="No external AI provider is configured; this answer uses available database facts.")

    # ---------------------------------------------------------
    # DASHBOARD
    # ---------------------------------------------------------

    @app.get("/dashboard")
    @login_required
    def dashboard():
        db = get_db()

        selected_warehouse = request.args.get(
            "warehouse_id",
            "all",
        )

        warehouses = db.execute(
            """
            SELECT *
            FROM warehouses
            WHERE is_active = 1
            ORDER BY name
            """
        ).fetchall()

        # Warehouse filter
        warehouse_id = None
        where = ""
        params = []

        if selected_warehouse != "all":
            try:
                warehouse_id = int(selected_warehouse)
            except (TypeError, ValueError):
                warehouse_id = None

        if warehouse_id:
            where = " WHERE p.warehouse_id = ? "
            params = [warehouse_id]

        # -----------------------------------------------------
        # Dashboard Metrics
        # -----------------------------------------------------

        metrics = dashboard_inventory_metrics(warehouse_id)

        # -----------------------------------------------------
        # Warehouse Capacity
        # -----------------------------------------------------

        warehouse_capacity = db.execute(
            """
            SELECT
                COALESCE(SUM(capacity_units), 0) AS capacity
            FROM warehouses
            WHERE is_active = 1
            """
            + (
                " AND id = ?"
                if warehouse_id
                else ""
            ),
            params,
        ).fetchone()["capacity"]

        # -----------------------------------------------------
        # Low Stock Products
        # -----------------------------------------------------

        low_stock_sql = """
            SELECT p.*, w.name AS warehouse_name,
                   sl.on_hand AS stock_on_hand,
                   MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired, 0) AS sellable_stock
            FROM stock_levels sl
            JOIN products p ON p.id = sl.product_id AND p.is_active = 1
            JOIN warehouses w ON w.id = sl.warehouse_id
            WHERE MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired, 0) <= p.reorder_level
        """
        low_stock_params = []
        if warehouse_id:
            low_stock_sql += " AND sl.warehouse_id = ?"
            low_stock_params.append(warehouse_id)
        low_stock_sql += " ORDER BY (p.reorder_level - MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired, 0)) DESC LIMIT 6"

        low_stock = db.execute(
            low_stock_sql,
            low_stock_params,
        ).fetchall()
                        # -----------------------------------------------------
        # All Active Products (for AI decision engine)
        # -----------------------------------------------------

        ai_products_sql = """
            SELECT
                p.*,
                w.name AS warehouse_name
            FROM products p
            JOIN warehouses w
                ON w.id = p.warehouse_id
            WHERE p.is_active = 1
        """

        ai_products_params = []

        if warehouse_id:
            ai_products_sql += " AND p.warehouse_id = ?"
            ai_products_params.append(warehouse_id)

        ai_products_sql += """
            ORDER BY p.name
        """

        ai_products = db.execute(
            ai_products_sql,
            ai_products_params,
        ).fetchall()

        # -----------------------------------------------------
        # Recent Inventory Activity
        # -----------------------------------------------------

        recent = db.execute(
            """
            SELECT
                p.name,
                p.sku,
                m.movement_type,
                m.quantity,
                m.created_at
            FROM inventory_movements m
            JOIN products p
                ON p.id = m.product_id
            ORDER BY m.created_at DESC
            LIMIT 8
            """
        ).fetchall()

        # -----------------------------------------------------
        # Categories
        # -----------------------------------------------------

        categories = db.execute(
            """
            SELECT p.category, COUNT(DISTINCT p.id) AS count,
                   SUM(MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired,0)*p.purchase_price) AS value
            FROM stock_levels sl JOIN products p ON p.id=sl.product_id
            WHERE p.is_active=1
              AND (? IS NULL OR sl.warehouse_id=?)
            GROUP BY p.category ORDER BY value DESC LIMIT 6
            """,
            (warehouse_id, warehouse_id),
        ).fetchall()

        # -----------------------------------------------------
        # Warehouse Utilization
        # -----------------------------------------------------

        utilization = (
            round(
                (
                    metrics["units"]
                    / warehouse_capacity
                    * 100
                ),
                1,
            )
            if warehouse_capacity
            else 0
        )

        # -----------------------------------------------------
        # RETAILIQ AI DECISIONS
        # -----------------------------------------------------

        decisions = []
        forecasts = forecast_products(ai_products, horizon_days=30)

        for product in ai_products:
            try:
                forecast_result = forecasts.get(product["id"])
                if isinstance(forecast_result, Exception):
                    raise forecast_result
                decision = decide_inventory_action(
                    product_id=product["id"],
                    horizon_days=30,
                    forecast_result=forecast_result,
                )

                decisions.append(decision)

            except Exception as exc:
                decisions.append(
                    {
                        "product_id": product["id"],
                        "product_name": product["name"],
                        "sku": product["sku"],
                        "warehouse": product["warehouse_name"],
                        "action": "ERROR",
                        "priority": "NORMAL",
                        "reason": (
                            "AI decision could not be calculated "
                            "for this product."
                        ),
                        "current_stock": product["current_stock"],
                        "forecast_demand": 0,
                        "recommended_quantity": 0,
                        "purchase_quantity": 0,
                        "transfer_quantity": 0,
                        "risk": "Unknown",
                        "error": str(exc),
                    }
                )

        # -----------------------------------------------------
        # Decision Summary
        # -----------------------------------------------------

        decision_summary = {
            "stockout_risks": sum(1 for d in decisions if d.get("risk") == "Stockout Risk"),
            "critical": sum(
                1
                for d in decisions
                if d.get("priority") == "CRITICAL"
            ),
            "high": sum(
                1
                for d in decisions
                if d.get("priority") == "HIGH"
            ),
            "buy": sum(
                1
                for d in decisions
                if d.get("action") in {
                    "BUY",
                    "TRANSFER_AND_BUY",
                }
            ),
            "transfer": sum(
                1
                for d in decisions
                if d.get("action") == "TRANSFER"
            ),
            "no_action": sum(
                1
                for d in decisions
                if d.get("action") == "NO_ACTION"
            ),
        }

        return render_template(
            "dashboard.html",
            metrics=metrics,
            utilization=utilization,
            capacity=warehouse_capacity,
            low_stock=low_stock,
            recent=recent,
            categories=categories,
            warehouses=warehouses,
            selected_warehouse=selected_warehouse,
            decisions=decisions,
            decision_summary=decision_summary,
        )

    @app.get("/inventory/valuation")
    @login_required
    def inventory_valuation():
        rows = get_db().execute("""
            SELECT p.id AS product_id, p.name, p.sku, w.name AS warehouse_name,
                   sl.on_hand, sl.reserved, sl.damaged, sl.expired,
                   MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired,0) AS sellable_stock,
                   p.purchase_price,
                   MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired,0)*MAX(p.purchase_price,0) AS inventory_value
            FROM stock_levels sl JOIN products p ON p.id=sl.product_id
            JOIN warehouses w ON w.id=sl.warehouse_id
            WHERE p.is_active=1
            ORDER BY p.name, w.name
        """).fetchall()
        return render_template("inventory/valuation.html", rows=rows,
                               total=sum(row["inventory_value"] for row in rows))

    @app.get("/dead-stock")
    @login_required
    def dead_stock():
        rows = analyze_inventory_movement()
        non_moving = [r for r in rows if r["movement_class"] in ("Potential dead stock", "Non-moving", "Slow-moving")]
        return render_template(
            "dead_stock.html", rows=rows,
            non_moving_units=sum(r["sellable_stock"] for r in non_moving),
            tied_up_value=sum(r["inventory_cost"] for r in non_moving),
            non_moving_days=app.config["NON_MOVING_DAYS"],
        )

    # ---------------------------------------------------------
    # WAREHOUSES
    # ---------------------------------------------------------

    @app.route("/warehouses", methods=["GET", "POST"])
    @login_required
    def warehouses():
        db = get_db()
        form = WarehouseForm()

        q = request.args.get(
            "q",
            "",
        ).strip()

        status = request.args.get(
            "status",
            "active",
        )

        if form.validate_on_submit():
            code = form.code.data.strip().upper()

            existing = db.execute(
                "SELECT 1 FROM warehouses WHERE code = ?",
                (code,),
            ).fetchone()

            if existing:
                form.code.errors.append(
                    "Warehouse code already exists."
                )
            else:
                db.execute(
                    """
                    INSERT INTO warehouses
                    (
                        name,
                        code,
                        location,
                        address,
                        city,
                        state,
                        pincode,
                        manager_name,
                        contact_number,
                        capacity_units,
                        capacity_unit,
                        created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        form.name.data.strip(),
                        code,
                        form.location.data.strip(),
                        form.address.data.strip(),
                        form.city.data.strip(),
                        form.state.data.strip(),
                        form.pincode.data.strip(),
                        form.manager_name.data.strip(),
                        form.contact_number.data.strip(),
                        form.capacity_units.data,
                        form.capacity_unit.data.strip(),
                        utcnow(),
                    ),
                )

                db.commit()

                flash(
                    "Warehouse created.",
                    "success",
                )

                return redirect(
                    url_for("warehouses")
                )

        sql = """
            SELECT
                w.*,
                COALESCE(
                    SUM(sl.on_hand),
                    0
                ) AS used_capacity
            FROM warehouses w
            LEFT JOIN stock_levels sl
                ON sl.warehouse_id = w.id
            WHERE 1 = 1
        """

        params = []

        if q:
            sql += """
                AND (
                    w.name LIKE ?
                    OR w.code LIKE ?
                    OR w.city LIKE ?
                )
            """

            params += [f"%{q}%"] * 3

        if status in ("active", "inactive"):
            sql += " AND w.is_active = ?"
            params.append(
                1 if status == "active" else 0
            )

        rows = db.execute(
            sql
            + """
                GROUP BY w.id
                ORDER BY w.name
            """,
            params,
        ).fetchall()

        return render_template(
            "warehouses/list.html",
            warehouses=rows,
            form=form,
            q=q,
            status=status,
        )

    @app.route(
        "/warehouses/<int:warehouse_id>",
        methods=["GET", "POST"],
    )
    @login_required
    def warehouse_detail(warehouse_id):
        db = get_db()

        warehouse = db.execute(
            "SELECT * FROM warehouses WHERE id = ?",
            (warehouse_id,),
        ).fetchone()

        if not warehouse:
            abort(404)

        form = WarehouseForm(
            obj=warehouse
        )

        if form.validate_on_submit():
            db.execute(
                """
                UPDATE warehouses
                SET
                    name = ?,
                    code = ?,
                    location = ?,
                    address = ?,
                    city = ?,
                    state = ?,
                    pincode = ?,
                    manager_name = ?,
                    contact_number = ?,
                    capacity_units = ?,
                    capacity_unit = ?
                WHERE id = ?
                """,
                (
                    form.name.data.strip(),
                    form.code.data.strip().upper(),
                    form.location.data.strip(),
                    form.address.data.strip(),
                    form.city.data.strip(),
                    form.state.data.strip(),
                    form.pincode.data.strip(),
                    form.manager_name.data.strip(),
                    form.contact_number.data.strip(),
                    form.capacity_units.data,
                    form.capacity_unit.data.strip(),
                    warehouse_id,
                ),
            )

            db.commit()

            flash(
                "Warehouse updated.",
                "success",
            )

            return redirect(
                url_for(
                    "warehouse_detail",
                    warehouse_id=warehouse_id,
                )
            )

        inventory = db.execute(
            """
            SELECT
                p.*,
                COALESCE(
                    sl.on_hand,
                    0
                ) AS warehouse_stock
            FROM products p
            LEFT JOIN stock_levels sl
                ON sl.product_id = p.id
                AND sl.warehouse_id = ?
            WHERE p.is_active = 1
            ORDER BY p.name
            """,
            (warehouse_id,),
        ).fetchall()

        used = sum(
            r["warehouse_stock"]
            for r in inventory
        )

        movements = db.execute(
            """
            SELECT
                m.*,
                p.name,
                p.sku
            FROM inventory_movements m
            JOIN products p
                ON p.id = m.product_id
            WHERE m.warehouse_id = ?
            ORDER BY m.created_at DESC
            LIMIT 25
            """,
            (warehouse_id,),
        ).fetchall()

        return render_template(
            "warehouses/detail.html",
            warehouse=warehouse,
            form=form,
            inventory=inventory,
            movements=movements,
            used=used,
        )

    @app.post(
        "/warehouses/<int:warehouse_id>/toggle"
    )
    @login_required
    def warehouse_toggle(warehouse_id):
        form = DeleteForm()

        if form.validate_on_submit():
            db = get_db()

            db.execute(
                """
                UPDATE warehouses
                SET is_active =
                    CASE
                        WHEN is_active = 1
                        THEN 0
                        ELSE 1
                    END
                WHERE id = ?
                """,
                (warehouse_id,),
            )

            db.commit()

            flash(
                "Warehouse status updated.",
                "success",
            )

        return redirect(
            url_for("warehouses")
        )

    # ---------------------------------------------------------
    # TRANSFERS
    # ---------------------------------------------------------

    @app.route(
        "/warehouse-transfers",
        methods=["GET", "POST"],
    )
    @app.route(
        "/transfers",
        methods=["GET", "POST"],
    )
    @login_required
    def transfers():
        db = get_db()

        form = TransferForm()

        warehouses = [
            (w["id"], w["name"])
            for w in db.execute(
                """
                SELECT id, name
                FROM warehouses
                WHERE is_active = 1
                ORDER BY name
                """
            )
        ]

        form.from_warehouse_id.choices = warehouses
        form.to_warehouse_id.choices = warehouses

        form.product_id.choices = [
            (
                p["id"],
                f"{p['sku']} — {p['name']}",
            )
            for p in db.execute(
                """
                SELECT id, sku, name
                FROM products
                WHERE is_active = 1
                ORDER BY name
                """
            )
        ]

        if form.validate_on_submit():
            if (
                form.from_warehouse_id.data
                == form.to_warehouse_id.data
            ):
                form.to_warehouse_id.errors.append(
                    "Choose a different destination warehouse."
                )
            else:
                available = db.execute(
                    """
                    SELECT MAX(on_hand - reserved - damaged - expired, 0) AS stock
                    FROM stock_levels
                    WHERE product_id = ?
                      AND warehouse_id = ?
                    """,
                    (
                        form.product_id.data,
                        form.from_warehouse_id.data,
                    ),
                ).fetchone()

                if (
                    not available
                    or available["stock"]
                    < form.quantity.data
                ):
                    form.quantity.errors.append(
                        "Source warehouse does not have enough stock."
                    )
                else:
                    db.execute(
                        """
                        INSERT INTO warehouse_transfers
                        (
                            product_id,
                            from_warehouse_id,
                            to_warehouse_id,
                            quantity,
                            notes,
                            created_at,
                            updated_at,
                            created_by
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            form.product_id.data,
                            form.from_warehouse_id.data,
                            form.to_warehouse_id.data,
                            form.quantity.data,
                            form.notes.data.strip(),
                            utcnow(),
                            utcnow(),
                            current_user.id,
                        ),
                    )

                    db.commit()

                    flash(
                        "Transfer saved as draft.",
                        "success",
                    )

                    return redirect(
                        url_for("transfers")
                    )

        rows = db.execute(
            """
            SELECT
                t.*,
                p.name,
                p.sku,
                fw.name AS from_name,
                tw.name AS to_name
            FROM warehouse_transfers t
            JOIN products p
                ON p.id = t.product_id
            JOIN warehouses fw
                ON fw.id = t.from_warehouse_id
            JOIN warehouses tw
                ON tw.id = t.to_warehouse_id
            ORDER BY t.created_at DESC
            """
        ).fetchall()

        return render_template(
            "warehouses/transfers.html",
            form=form,
            transfers=rows,
        )

    @app.post(
        "/transfers/<int:transfer_id>/<string:action>"
    )
    @login_required
    def transfer_action(
        transfer_id,
        action,
    ):
        if action not in (
            "approved",
            "in_transit",
            "completed",
            "cancelled",
        ):
            abort(404)

        db = get_db()

        db.execute("BEGIN IMMEDIATE")
        transfer = db.execute(
            """
            SELECT *
            FROM warehouse_transfers
            WHERE id = ?
            """,
            (transfer_id,),
        ).fetchone()

        if not transfer:
            db.rollback()
            abort(404)

        valid_previous = {
            "approved": {"draft"},
            "in_transit": {"approved"},
            "completed": {"in_transit"},
            "cancelled": {"draft", "approved"},
        }
        if transfer["status"] not in valid_previous[action]:
            db.rollback()
            flash("This transfer cannot move from its current status.", "danger")
            return redirect(url_for("transfers"))

        now = utcnow()
        if action == "approved":
            source = db.execute(
                """
                SELECT MAX(on_hand-reserved-damaged-expired, 0) AS available
                FROM stock_levels
                WHERE product_id = ?
                  AND warehouse_id = ?
                """,
                (
                    transfer["product_id"],
                    transfer["from_warehouse_id"],
                ),
            ).fetchone()

            if (
                not source
                or source["available"]
                < transfer["quantity"]
            ):
                db.rollback()
                flash("Source sellable stock is no longer sufficient.", "danger")
                return redirect(
                    url_for("transfers")
                )

            changed = db.execute(
                """
                UPDATE stock_levels
                SET reserved = reserved + ?, updated_at = ?
                WHERE product_id = ?
                  AND warehouse_id = ?
                  AND on_hand - reserved - damaged - expired >= ?
                """,
                (
                    transfer["quantity"],
                    now,
                    transfer["product_id"],
                    transfer["from_warehouse_id"],
                    transfer["quantity"],
                ),
            ).rowcount
            if not changed:
                db.rollback()
                flash("Source stock changed while approving this transfer.", "danger")
                return redirect(url_for("transfers"))

        elif action == "in_transit":
            changed = db.execute(
                """
                UPDATE stock_levels
                SET on_hand = on_hand - ?, reserved = reserved - ?, updated_at = ?
                WHERE product_id=? AND warehouse_id=?
                  AND on_hand >= ? AND reserved >= ?
                """,
                (transfer["quantity"], transfer["quantity"], now,
                 transfer["product_id"], transfer["from_warehouse_id"],
                 transfer["quantity"], transfer["quantity"]),
            ).rowcount
            if not changed:
                db.rollback()
                flash("Reserved source stock is no longer available for dispatch.", "danger")
                return redirect(url_for("transfers"))
            db.execute("""
                INSERT INTO inventory_movements
                    (product_id,warehouse_id,movement_type,quantity,reference,notes,created_at,created_by)
                VALUES (?,?, 'transfer_out', ?,?,?,?,?)
            """, (transfer["product_id"], transfer["from_warehouse_id"],
                  -transfer["quantity"], f"Transfer #{transfer_id}", transfer["notes"], now, current_user.id))
            db.execute("""
                UPDATE products SET current_stock=MAX(current_stock-?,0), updated_at=?
                WHERE id=? AND warehouse_id=?
            """, (transfer["quantity"], now, transfer["product_id"], transfer["from_warehouse_id"]))

        elif action == "completed":
            db.execute(
                """
                INSERT INTO stock_levels
                (
                    product_id,
                    warehouse_id,
                    on_hand,
                    updated_at
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(
                    product_id,
                    warehouse_id
                )
                DO UPDATE SET
                    on_hand =
                        on_hand
                        + excluded.on_hand,
                    updated_at =
                        excluded.updated_at
                """,
                (
                    transfer["product_id"],
                    transfer["to_warehouse_id"],
                    transfer["quantity"],
                    now,
                ),
            )
            db.execute("""
                INSERT INTO inventory_movements
                    (product_id,warehouse_id,movement_type,quantity,reference,notes,created_at,created_by)
                VALUES (?,?, 'transfer_in', ?,?,?,?,?)
            """, (transfer["product_id"], transfer["to_warehouse_id"],
                  transfer["quantity"], f"Transfer #{transfer_id}", transfer["notes"], now, current_user.id))
            db.execute("""
                UPDATE products SET current_stock=current_stock+?, updated_at=?
                WHERE id=? AND warehouse_id=?
            """, (transfer["quantity"], now, transfer["product_id"], transfer["to_warehouse_id"]))

        elif action == "cancelled" and transfer["status"] == "approved":
            changed = db.execute("""
                UPDATE stock_levels SET reserved=reserved-?, updated_at=?
                WHERE product_id=? AND warehouse_id=? AND reserved>=?
            """, (transfer["quantity"], now, transfer["product_id"],
                  transfer["from_warehouse_id"], transfer["quantity"])).rowcount
            if not changed:
                db.rollback()
                flash("The transfer reservation could not be released safely.", "danger")
                return redirect(url_for("transfers"))

        db.execute(
            """
            UPDATE warehouse_transfers
            SET status=?, updated_at=?,
                approved_at=CASE WHEN ?='approved' THEN ? ELSE approved_at END,
                approved_by=CASE WHEN ?='approved' THEN ? ELSE approved_by END,
                dispatched_at=CASE WHEN ?='in_transit' THEN ? ELSE dispatched_at END,
                dispatched_by=CASE WHEN ?='in_transit' THEN ? ELSE dispatched_by END,
                dispatched_quantity=CASE WHEN ?='in_transit' THEN quantity ELSE dispatched_quantity END,
                received_at=CASE WHEN ?='completed' THEN ? ELSE received_at END,
                received_by=CASE WHEN ?='completed' THEN ? ELSE received_by END,
                received_quantity=CASE WHEN ?='completed' THEN quantity ELSE received_quantity END,
                completed_by=CASE WHEN ?='completed' THEN ? ELSE completed_by END
            WHERE id = ?
            """,
            (
                action,
                now,
                action, now, action, current_user.id,
                action, now, action, current_user.id, action,
                action, now, action, current_user.id, action,
                action, current_user.id,
                transfer_id,
            ),
        )

        db.commit()

        flash(
            f"Transfer marked {action.replace('_', ' ')}.",
            "success",
        )

        return redirect(
            url_for("transfers")
        )

    # ---------------------------------------------------------
    # INVENTORY
    # ---------------------------------------------------------

    @app.get("/inventory")
    @login_required
    def inventory():
        q = request.args.get(
            "q",
            "",
        ).strip()

        stock = request.args.get(
            "stock",
            "all",
        )

        sql = """
            SELECT
                p.*,
                MAX(COALESCE(sl.on_hand,p.current_stock)-COALESCE(sl.reserved,0)-COALESCE(sl.damaged,0)-COALESCE(sl.expired,0),0) AS sellable_stock,
                w.name AS warehouse_name,
                s.name AS supplier_name
            FROM products p
            JOIN warehouses w
                ON w.id = p.warehouse_id
            LEFT JOIN stock_levels sl
                ON sl.product_id=p.id AND sl.warehouse_id=p.warehouse_id
            LEFT JOIN suppliers s
                ON s.id = p.supplier_id
            WHERE p.is_active = 1
        """

        params = []

        if q:
            sql += """
                AND (
                    p.name LIKE ?
                    OR p.sku LIKE ?
                    OR p.category LIKE ?
                )
            """

            params += [f"%{q}%"] * 3

        if stock == "low":
            sql += """
                AND p.current_stock <= p.reorder_level
            """

        if stock == "healthy":
            sql += """
                AND p.current_stock > p.reorder_level
            """

        sql += """
            ORDER BY p.updated_at DESC
        """

        products = get_db().execute(
            sql,
            params,
        ).fetchall()

        product_counts = inventory_listing_counts(q, stock)

        return render_template(
            "inventory/list.html",
            products=products,
            q=q,
            stock=stock,
            product_counts=product_counts,
        )

    # ---------------------------------------------------------
    # PRODUCT CREATE
    # ---------------------------------------------------------

    @app.route(
        "/inventory/new",
        methods=["GET", "POST"],
    )
    @login_required
    def product_create():
        form = product_form()

        if form.validate_on_submit():
            db = get_db()

            if db.execute(
                "SELECT id FROM products WHERE sku = ?",
                (form.sku.data.strip(),),
            ).fetchone():
                form.sku.errors.append(
                    "SKU already exists."
                )
            else:
                values = product_values(form)

                cursor = db.execute(
                    """
                    INSERT INTO products
                    (
                        sku,
                        name,
                        category,
                        description,
                        warehouse_id,
                        supplier_id,
                        purchase_price,
                        selling_price,
                        current_stock,
                        reorder_level,
                        safety_stock,
                        expiry_date,
                        created_at,
                        updated_at,
                        created_by
                    )
                    VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        *values,
                        utcnow(),
                        utcnow(),
                        current_user.id,
                    ),
                )

                db.execute(
                    """
                    INSERT INTO stock_levels(product_id, warehouse_id, on_hand, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(product_id, warehouse_id) DO UPDATE SET
                        on_hand = excluded.on_hand, updated_at = excluded.updated_at
                    """,
                    (cursor.lastrowid, form.warehouse_id.data, form.current_stock.data, utcnow()),
                )

                db.execute(
                    """
                    INSERT INTO inventory_movements
                    (
                        product_id,
                        movement_type,
                        quantity,
                        reference,
                        created_at,
                        created_by
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cursor.lastrowid,
                        "opening",
                        form.current_stock.data,
                        "Initial inventory",
                        utcnow(),
                        current_user.id,
                    ),
                )

                db.commit()

                flash(
                    "Product added to inventory.",
                    "success",
                )

                return redirect(
                    url_for("inventory")
                )

        return render_template(
            "inventory/form.html",
            form=form,
            page_title="Add product",
            product=None,
        )

    # ---------------------------------------------------------
    # PRODUCT EDIT
    # ---------------------------------------------------------

    @app.route(
        "/inventory/<int:product_id>/edit",
        methods=["GET", "POST"],
    )
    @login_required
    def product_edit(product_id):
        db = get_db()

        product = db.execute(
            """
            SELECT *
            FROM products
            WHERE id = ?
              AND is_active = 1
            """,
            (product_id,),
        ).fetchone()

        if not product:
            abort(404)

        form = product_form(product)

        if form.validate_on_submit():
            duplicate = db.execute(
                """
                SELECT id
                FROM products
                WHERE sku = ?
                  AND id <> ?
                """,
                (
                    form.sku.data.strip(),
                    product_id,
                ),
            ).fetchone()

            if duplicate:
                form.sku.errors.append(
                    "SKU already exists."
                )
            elif form.current_stock.data != product["current_stock"]:
                form.current_stock.errors.append(
                    "Use Record stock movement to change stock so the ledger stays consistent."
                )
            elif form.warehouse_id.data != product["warehouse_id"]:
                form.warehouse_id.errors.append(
                    "Change warehouse stock through a transfer, not product details."
                )
            else:
                values = product_values(form)

                db.execute(
                    """
                    UPDATE products
                    SET
                        sku = ?,
                        name = ?,
                        category = ?,
                        description = ?,
                        warehouse_id = ?,
                        supplier_id = ?,
                        purchase_price = ?,
                        selling_price = ?,
                        current_stock = ?,
                        reorder_level = ?,
                        safety_stock = ?,
                        expiry_date = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        *values,
                        utcnow(),
                        product_id,
                    ),
                )

                db.commit()

                flash(
                    "Product details updated.",
                    "success",
                )

                return redirect(
                    url_for(
                        "product_detail",
                        product_id=product_id,
                    )
                )

        return render_template(
            "inventory/form.html",
            form=form,
            page_title="Edit product",
            product=product,
        )

    # ---------------------------------------------------------
    # PRODUCT DETAIL
    # ---------------------------------------------------------

    @app.get(
        "/inventory/<int:product_id>"
    )
    @login_required
    def product_detail(product_id):
        db = get_db()

        product = db.execute(
            """
            SELECT
                p.*,
                w.name AS warehouse_name,
                s.name AS supplier_name,
                s.lead_time_days
            FROM products p
            JOIN warehouses w
                ON w.id = p.warehouse_id
            LEFT JOIN suppliers s
                ON s.id = p.supplier_id
            WHERE p.id = ?
              AND p.is_active = 1
            """,
            (product_id,),
        ).fetchone()

        if not product:
            abort(404)

        movements = db.execute(
            """
            SELECT *
            FROM inventory_movements
            WHERE product_id = ?
            ORDER BY created_at DESC
            LIMIT 20
            """,
            (product_id,),
        ).fetchall()

        return render_template(
            "inventory/detail.html",
            product=product,
            movements=movements,
            form=MovementForm(),
        )

    # ---------------------------------------------------------
    # PRODUCT MOVEMENT
    # ---------------------------------------------------------

    @app.post(
        "/inventory/<int:product_id>/movement"
    )
    @login_required
    def product_movement(product_id):
        form = MovementForm()
        db = get_db()

        product = db.execute(
            """
            SELECT *
            FROM products
            WHERE id = ?
              AND is_active = 1
            """,
            (product_id,),
        ).fetchone()

        if not product:
            abort(404)

        if form.validate_on_submit():
            direction = (
                -1
                if form.movement_type.data == "sale"
                else 1
            )

            change = (
                direction
                * form.quantity.data
            )
            warehouse_stock = db.execute(
                "SELECT on_hand FROM stock_levels WHERE product_id = ? AND warehouse_id = ?",
                (product_id, product["warehouse_id"]),
            ).fetchone()

            if (
                product["current_stock"]
                + change
                < 0
                or (change < 0 and (not warehouse_stock or warehouse_stock["on_hand"] < -change))
            ):
                flash(
                    "This movement would make stock negative.",
                    "danger",
                )
            else:
                db.execute(
                    """
                    UPDATE products
                    SET
                        current_stock =
                            current_stock + ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        change,
                        utcnow(),
                        product_id,
                    ),
                )

                db.execute(
                    """
                    INSERT INTO stock_levels(product_id, warehouse_id, on_hand, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(product_id, warehouse_id) DO UPDATE SET
                        on_hand = on_hand + excluded.on_hand, updated_at = excluded.updated_at
                    """,
                    (product_id, product["warehouse_id"], change, utcnow()),
                )

                db.execute(
                    """
                    INSERT INTO inventory_movements
                    (
                        product_id,
                        warehouse_id,
                        movement_type,
                        quantity,
                        reference,
                        notes,
                        created_at,
                        created_by
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        product_id,
                        product["warehouse_id"],
                        form.movement_type.data,
                        change,
                        form.reference.data.strip(),
                        form.notes.data.strip(),
                        utcnow(),
                        current_user.id,
                    ),
                )

                db.commit()

                flash(
                    "Stock movement recorded.",
                    "success",
                )

        return redirect(
            url_for(
                "product_detail",
                product_id=product_id,
            )
        )

    # ---------------------------------------------------------
    # PRODUCT DELETE
    # ---------------------------------------------------------

    @app.post(
        "/inventory/<int:product_id>/delete"
    )
    @login_required
    def product_delete(product_id):
        form = DeleteForm()

        if form.validate_on_submit():
            get_db().execute(
                """
                UPDATE products
                SET
                    is_active = 0,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    utcnow(),
                    product_id,
                ),
            )

            get_db().commit()

            flash(
                "Product archived. Its movement history is retained.",
                "success",
            )

        return redirect(
            url_for("inventory")
        )

    # ---------------------------------------------------------
    # DATA IMPORT
    # ---------------------------------------------------------

    @app.route(
        "/data/import",
        methods=["GET", "POST"],
    )
    @login_required
    def data_import():
        form = SalesImportForm()

        if form.validate_on_submit():
            uploads = os.path.join(
                app.root_path,
                "uploads",
            )

            os.makedirs(
                uploads,
                exist_ok=True,
            )

            path = os.path.join(
                uploads,
                "retail_sales_import.csv",
            )

            form.file.data.save(path)

            try:
                outcome = import_sales_csv(path)

                flash(
                    f"Imported {outcome['rows']:,} clean sales records.",
                    "success",
                )

                return redirect(
                    url_for("analytics")
                )

            except ValueError as error:
                flash(
                    str(error),
                    "danger",
                )

        return render_template(
            "data_import.html",
            form=form,
        )

    # ---------------------------------------------------------
    # ANALYTICS
    # ---------------------------------------------------------

    @app.get("/analytics")
    @login_required
    def analytics():
        filters = {
            "date_from": request.args.get("date_from", ""),
            "date_to": request.args.get("date_to", ""),
            "warehouse": request.args.get("warehouse", ""),
            "category": request.args.get("category", ""),
        }
        for key in ("date_from", "date_to"):
            if filters[key]:
                try:
                    date.fromisoformat(filters[key])
                except ValueError:
                    filters[key] = ""
        if filters["date_from"] and filters["date_to"] and filters["date_from"] > filters["date_to"]:
            filters["date_from"], filters["date_to"] = filters["date_to"], filters["date_from"]
        return render_template(
            "analytics.html",
            analytics=dashboard_analytics(filters),
            segments=inventory_segments(filters),
        )

    # ---------------------------------------------------------
    # FORECAST
    # ---------------------------------------------------------

    @app.route(
        "/forecast",
        methods=["GET", "POST"],
    )
    @login_required
    def forecast():
        db = get_db()

        products = db.execute(
            """
            SELECT id, name, sku
            FROM products
            WHERE is_active = 1
            ORDER BY name
            """
        ).fetchall()

        forecast_result = None

        if request.method == "POST":
            try:
                if request.form.get("action") == "train":
                    result = train_forecast_model(
                        current_user.id
                    )

                    flash(
                        (
                            f"{result['best']['name']} selected "
                            f"after comparing "
                            f"{len(result['all'])} models across "
                            f"{result['records']:,} records."
                        ),
                        "success",
                    )

                    return render_template(
                        "forecast.html",
                        products=products,
                        training=result,
                        forecast_result=None,
                        last=None,
                    )

                forecast_result = forecast_product(
                    int(request.form["product_id"]),
                    int(
                        request.form.get(
                            "horizon",
                            30,
                        )
                    ),
                )

            except (
                ValueError,
                KeyError,
            ) as error:
                return (
                    f"<h3 style='color:red;font-family:sans-serif'>Training error:</h3>"
                    f"<pre style='background:#fee;padding:15px'>{error}</pre>"
                    f"<a href='/forecast'>← Back to forecast</a>"
                ), 400
                    
                    
                

        last = db.execute(
            """
            SELECT *
            FROM ml_runs
            WHERE run_type = 'forecast'
            ORDER BY created_at DESC
            LIMIT 1
            """
        ).fetchone()

        training = None
        if last:
            try:
                saved = json.loads(last["metrics_json"] or "{}")
                model_rows = saved.get("all_models", [])
                selected_name = saved.get("selected_model") or last["model_name"]
                for item in model_rows:
                    item["selected"] = item.get("name", item.get("model")) == selected_name
                    if item["selected"]:
                        item["status"] = "Selected production model"
                    elif item.get("status") != "Baseline":
                        item["status"] = item.get("status") or "Evaluated"
                training = {
                    "best": saved.get("best_model") or next((x for x in model_rows if x.get("selected")), {}),
                    "all": model_rows,
                    "records": saved.get("test_rows", 0),
                    "strongest_baseline": saved.get("strongest_baseline"),
                    "improvement_vs_baseline_percent": saved.get("improvement_vs_baseline_percent"),
                    "validation_method": saved.get("validation_method", "Legacy chronological holdout; evaluation used the stored run."),
                    "test_start": saved.get("test_start"),
                    "test_end": saved.get("test_end"),
                    "selected_model": selected_name,
                    "selection_note": saved.get("selection_note") or model_selection_summary(model_rows, selected_name),
                }
            except (TypeError, ValueError, AttributeError):
                app.logger.warning("Could not read saved forecast comparison run %s", last["id"])

        return render_template(
            "forecast.html",
            products=products,
            training=training,
            forecast_result=forecast_result,
            last=last,
        )

    # ---------------------------------------------------------
    # ADVANCED ML
    # ---------------------------------------------------------

    @app.post(
        "/advanced/<string:module>"
    )
    @login_required
    def advanced(module):
        try:
            runners = {
                "segmentation": run_segmentation,
                "classification": run_classification,
                "association": run_association,
                "q_learning": run_q_learning,
            }

            if module not in runners:
                abort(404)

            result = runners[module](
                current_user.id
            )

            return render_template(
                "advanced.html",
                module=module,
                result=result,
            )

        except ValueError as error:
            flash(
                str(error),
                "danger",
            )

            return redirect(
                url_for("analytics")
            )

    # ---------------------------------------------------------
    # REPORTS
    # ---------------------------------------------------------

    @app.get("/reports")
    @login_required
    def reports():
        count = get_db().execute(
            """
            SELECT COUNT(*) AS count
            FROM sales_transactions
            """
        ).fetchone()["count"]

        return render_template(
            "reports.html",
            sales_records=count,
        )

    @app.get(
        "/reports/<string:format>"
    )
    @login_required
    def report_download(format):
        if format == "csv":
            return app.response_class(
                csv_report(),
                mimetype="text/csv",
                headers={
                    "Content-Disposition":
                        "attachment; "
                        "filename=inventory-report.csv"
                },
            )

        if format == "xlsx":
            return send_file(
                excel_report(),
                as_attachment=True,
                download_name=(
                    "retail-intelligence-report.xlsx"
                ),
                mimetype=(
                    "application/"
                    "vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"
                ),
            )

        if format == "pdf":
            return app.response_class(
                pdf_report(),
                mimetype="application/pdf",
                headers={
                    "Content-Disposition":
                        "attachment; "
                        "filename=inventory-report.pdf"
                },
            )

        abort(404)

    init_db(app)

    return app


@login_manager.user_loader
def load_user(user_id):
    row = get_db().execute(
        "SELECT * FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()

    return User(row) if row else None


def product_form(product=None):
    db = get_db()

    form = ProductForm(
        obj=product
    )

    form.warehouse_id.choices = [
        (r["id"], r["name"])
        for r in db.execute(
            """
            SELECT id, name
            FROM warehouses
            WHERE is_active = 1
            ORDER BY name
            """
        )
    ]

    form.supplier_id.choices = [
        (0, "No assigned supplier")
    ] + [
        (r["id"], r["name"])
        for r in db.execute(
            """
            SELECT id, name
            FROM suppliers
            WHERE is_active = 1
            ORDER BY name
            """
        )
    ]

    if product and request.method == "GET":
        form.supplier_id.data = (
            product["supplier_id"] or 0
        )

    return form


def product_values(form):
    return (
        form.sku.data.strip().upper(),
        form.name.data.strip(),
        form.category.data.strip(),
        form.description.data.strip(),
        form.warehouse_id.data,
        form.supplier_id.data or None,
        float(form.purchase_price.data),
        float(form.selling_price.data),
        form.current_stock.data,
        form.reorder_level.data,
        form.safety_stock.data,
        form.expiry_date.data.strip() or None,
    )


def answer_inventory_question(db, message):
    """Route Copilot questions to grounded database and service-backed answers."""
    import re
    from difflib import SequenceMatcher

    query = re.sub(r"[^\w\s-]", " ", message.casefold())
    query = re.sub(r"\s+", " ", query).strip()
    # Common chat spelling and Hinglish wording.
    query = re.sub(r"\b(restok|restockk|re-stok)\b", "restock", query)
    query = re.sub(r"\b(stok|stockk)\b", "stock", query)
    query = re.sub(r"\b(kitna|kitne) stock\b", "stock quantity", query)
    products = db.execute(
        "SELECT p.id, p.sku, p.name, p.current_stock, p.reorder_level, w.name AS warehouse "
        "FROM products p LEFT JOIN warehouses w ON w.id=p.warehouse_id "
        "WHERE p.is_active=1 ORDER BY p.name"
    ).fetchall()

    def has(*terms):
        return any(re.search(r"\b" + re.escape(term) + r"\b", query) for term in terms)

    # Prefer exact SKU/name matches, then a unique fuzzy product-name match.
    matched = [p for p in products if re.search(r"\b" + re.escape(p["sku"].casefold()) + r"\b", query)
               or p["name"].casefold() in query]
    if not matched:
        candidates = [(SequenceMatcher(None, query, p["name"].casefold()).ratio(), p) for p in products]
        candidates = [(score, p) for score, p in candidates if score >= 0.72 and any(t in query for t in p["name"].casefold().split() if len(t) > 3)]
        if candidates:
            best = max(score for score, _ in candidates)
            matched = [p for score, p in candidates if score == best]
    if len(matched) > 1:
        return "More than one product matches. Please specify a product name or SKU: " + ", ".join(f"{p['name']} ({p['sku']})" for p in matched[:8]) + "."
    product = matched[0] if matched else None

    if has("inventory value", "inventory valuation", "stock value", "value of inventory"):
        metrics = dashboard_inventory_metrics()
        return (f"Sellable inventory value is ₹{metrics['inventory_value']:,.2f} at purchase/unit cost, "
                f"covering {metrics['products']} active products and {metrics['units']:,} sellable units. "
                "Sellable stock excludes reserved, damaged, and expired units.")

    if has("model comparison", "model performance", "selected model", "forecast model"):
        run = db.execute("SELECT model_name,metrics_json,created_at FROM ml_runs WHERE run_type='forecast' ORDER BY created_at DESC LIMIT 1").fetchone()
        if not run:
            return "No saved forecast model evaluation is available yet."
        try:
            metrics = json.loads(run["metrics_json"] or "{}")
            selected = metrics.get("best_model", {})
            return (f"Selected production model: {run['model_name']}. Saved evaluation: "
                    f"MAE {selected.get('mae','unavailable')}, RMSE {selected.get('rmse','unavailable')}, "
                    f"WAPE {selected.get('wape','unavailable')}%. The stored run used "
                    f"{metrics.get('test_rows','unknown')} evaluation samples.")
        except (TypeError, ValueError):
            return "A saved forecast model run exists, but its evaluation record could not be read."

    def decision_text(p):
        try:
            d = decide_inventory_action(p["id"], horizon_days=30)
            return (f"Risk: {d.get('risk') or 'not classified'}; available stock: {d['current_stock']}; "
                    f"30-day forecast demand: {d['forecast_demand']}; projected stock: {d['projected_stock']}; "
                    f"recommended action: {d['action']} ({d['recommended_quantity']} units, "
                    f"purchase {d['purchase_quantity']}, transfer {d['transfer_quantity']}). {d['reason']}")
        except (ValueError, FileNotFoundError, KeyError, TypeError) as exc:
            return f"A decision is unavailable: {exc}"

    # Specific intents precede general product and risk rules.
    if has("highest sales", "most sales", "top selling", "best selling", "best sellers", "top sellers"):
        rows = db.execute("SELECT product_sku, MAX(product_name) AS name, SUM(MAX(quantity-returned_quantity,0)) AS units, COUNT(*) AS rows FROM sales_transactions GROUP BY product_sku ORDER BY units DESC LIMIT 10").fetchall()
        if not rows:
            return "No sales transaction data is available, so I cannot rank products by sales."
        return "Top products by recorded sales units:\n" + "\n".join(f"{r['name']} ({r['product_sku']}): {r['units']} units across {r['rows']} rows." for r in rows)

    if has("dead stock", "non-moving", "non moving", "no movement", "not moving"):
        movement = analyze_inventory_movement()
        if product:
            movement = [row for row in movement if row["product_id"] == product["id"]]
        candidates = [row for row in movement if row["movement_class"] in (
            "Potential dead stock", "Non-moving", "Slow-moving", "Insufficient mapped history", "Insufficient history"
        )]
        if candidates:
            return "Evidence-based movement review (rule-based, not a claim that stock is obsolete):\n" + "\n".join(
                f"{row['name']} ({row['sku']}) at {row['warehouse_name']}: {row['movement_class']}, "
                f"{row['sellable_stock']} sellable units, {row['days_since_last_sale'] if row['days_since_last_sale'] is not None else 'unknown'} days since mapped sale. "
                f"Evidence: {row['reason']} Suggested review: {row['recommendation']}"
                for row in candidates[:20]
            )
        return "No slow or non-moving stock is identified by the configured mapped-sales thresholds."

    if has("forecast", "forecasting", "demand") and not has("highest", "most", "top", "sales"):
        if product:
            try:
                f = forecast_product(product["id"], horizon_days=30)
                return f"{product['name']} ({product['sku']}), 30-day demand forecast: {f['demand']} units (daily average {f['daily']}); risk: {f['risk']}; projected stock: {f['projected_stock']}. This is a model forecast, not recorded sales."
            except (ValueError, FileNotFoundError, KeyError, TypeError) as exc:
                return f"A forecast for {product['name']} ({product['sku']}) is unavailable: {exc}"
        if not products:
            return "No active products are available to forecast."
        results, failures = [], []
        for p in products:
            try:
                f = forecast_product(p["id"], horizon_days=30)
                results.append(f"{p['name']} ({p['sku']}): {f['demand']} units / 30 days; risk {f['risk']}.")
            except (ValueError, FileNotFoundError, KeyError, TypeError) as exc:
                failures.append(f"{p['name']}: {exc}")
        if results:
            return "30-day demand forecasts (model estimates):\n" + "\n".join(results) + ("\nUnavailable: " + "; ".join(failures) if failures else "")
        return "No product forecasts are available. " + "; ".join(failures)

    if product and (has("purchase", "buy", "order", "replenishment", "replenishing", "replenish", "restocking", "restock", "reorder", "risk", "why", "decision", "action") or has("how much")):
        return f"{product['name']} ({product['sku']}): " + decision_text(product)
    if product and has("sales", "sold", "sell", "selling", "units"):
        sales = db.execute("SELECT COUNT(*) AS rows, COALESCE(SUM(MAX(quantity-returned_quantity,0)),0) AS units FROM sales_transactions WHERE upper(product_sku)=upper(?)", (product["sku"],)).fetchone()
        if not sales["rows"]:
            return f"No recorded sales transactions are available for {product['name']} (SKU {product['sku']}); I cannot report its sold quantity."
        return f"Recorded sales for {product['name']} (SKU {product['sku']}): {sales['units']} units across {sales['rows']} transaction rows."
    if product and has("sales", "sold", "sell", "selling", "units"):
        sales = db.execute("SELECT COUNT(*) AS rows, COALESCE(SUM(MAX(quantity-returned_quantity,0)),0) AS units FROM sales_transactions WHERE upper(product_sku)=upper(?)", (product["sku"],)).fetchone()
        if not sales["rows"]:
            return f"No recorded sales transactions are available for {product['name']} (SKU {product['sku']}); I cannot report its sold quantity."
        return f"Recorded sales for {product['name']} (SKU {product['sku']}): {sales['units']} units across {sales['rows']} transaction rows."
    if has("replenish", "replenishment", "replenishing", "restocking", "restock", "reorder", "purchase", "buy"):
        if not products:
            return "There are no active products to evaluate for replenishment."
        found, failed = [], []
        for p in products:
            try:
                d = decide_inventory_action(p["id"])
                if d.get("action") in ("BUY", "TRANSFER", "TRANSFER_AND_BUY"):
                    found.append(f"{p['name']} ({p['sku']}): stock {d['current_stock']}; forecast {d['forecast_demand']}; {d['action']} {d['recommended_quantity']} units. {d['reason']}")
            except (ValueError, FileNotFoundError, KeyError, TypeError) as exc:
                failed.append(f"{p['name']} ({exc})")
        if found:
            return "Replenishment recommendations from the decision engine:\n" + "\n".join(found)
        if failed:
            return "Replenishment could not be assessed because forecast/history data is unavailable for: " + ", ".join(failed) + "."
        return "The decision engine evaluated all active products; none currently require a purchase or transfer."

    if has("risk", "stockout", "shortage", "critical", "at risk"):
        if product:
            return f"{product['name']} ({product['sku']}): " + decision_text(product)
        assessed, failed = [], []
        for p in products:
            try:
                d = decide_inventory_action(p["id"])
                if d.get("risk", "").casefold() in ("stockout risk", "low stock", "overstock") or d.get("priority") in ("HIGH", "CRITICAL"):
                    assessed.append(f"{p['name']} ({p['sku']}): {d.get('risk')}; stock {d['current_stock']}; forecast {d['forecast_demand']}; {d['action']} {d['recommended_quantity']}. {d['reason']}")
            except (ValueError, FileNotFoundError, KeyError, TypeError) as exc:
                failed.append(f"{p['name']} ({exc})")
        if assessed:
            return "Products flagged for inventory risk review:\n" + "\n".join(assessed)
        if failed:
            return "Risk assessment unavailable because forecast/history data is missing for: " + "; ".join(failed)
        return "The decision engine evaluated all active products; none met its risk criteria."

    if has("warehouse", "warehouses") and has("excess", "surplus", "overstock", "stock"):
        excess, failed = {}, []
        for p in products:
            try:
                d = decide_inventory_action(p["id"])
                if str(d.get("risk", "")).casefold() == "overstock":
                    key = p["warehouse"] or "Warehouse not assigned"
                    excess[key] = excess.get(key, 0) + d["current_stock"]
            except (ValueError, FileNotFoundError, KeyError, TypeError) as exc:
                failed.append(f"{p['name']} ({exc})")
        if excess:
            return "Warehouses with products classified as overstock by the decision engine:\n" + "\n".join(f"{name}: {units} units in classified overstock products." for name, units in excess.items())
        if failed:
            return "Warehouse excess cannot be assessed because forecast/history data is missing for: " + "; ".join(failed)
        return "The decision engine evaluated active products; no products are currently classified as overstock, so no warehouse is flagged for excess stock."

    if product and has("stock", "inventory", "on hand", "available", "how many", "quantity"):
        stock = db.execute("SELECT on_hand,reserved,damaged,expired FROM stock_levels WHERE product_id=? AND warehouse_id=(SELECT warehouse_id FROM products WHERE id=?)", (product["id"], product["id"])).fetchone()
        on_hand = stock["on_hand"] if stock else product["current_stock"]
        reserved = stock["reserved"] if stock else 0
        unavailable = (stock["damaged"] + stock["expired"]) if stock else 0
        return f"{product['name']} (SKU {product['sku']}) has {on_hand} units on hand ({max(0, on_hand-reserved-unavailable)} sellable, {reserved} reserved, {unavailable} damaged or expired) at {product['warehouse'] or 'an unassigned warehouse'}; reorder level {product['reorder_level']}."

    if has("missing", "unmapped", "data quality", "mapping"):
        total = db.execute("SELECT COUNT(*) FROM sales_transactions").fetchone()[0]
        unmapped = db.execute("SELECT COUNT(*) FROM sales_transactions WHERE product_id IS NULL").fetchone()[0]
        return f"Sales data quality: {unmapped} of {total} transaction rows have no product_id."
    if product:
        return f"{product['name']} ({product['sku']}): stock {product['current_stock']}; reorder level {product['reorder_level']} at {product['warehouse'] or 'warehouse not assigned'}. Ask about stock, sales, forecast, risk, or replenishment for this product."
    return "I can answer questions about current product stock, recorded sales, forecast availability, inventory risk, dead stock, replenishment, and warehouse stock. Please ask about one of those topics and name a product when relevant."
