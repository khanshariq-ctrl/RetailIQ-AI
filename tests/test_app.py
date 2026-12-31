import json
import os
import tempfile
import unittest
import sqlite3
from unittest.mock import patch

from app import create_app


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.path = tempfile.mktemp(suffix=".db")
        os.environ["DATABASE_PATH"] = self.path
        os.environ["SECRET_KEY"] = "test-secret-for-retailiq-tests-32chars-minimum"
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = self.app.test_client()

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)
        os.environ.pop("DATABASE_PATH", None)

    def test_landing_and_auth_protection(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_health_and_readiness(self):
        for path in ("/health", "/readiness"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["status"], "ok")
            self.assertEqual(response.json["database"], "ok")
            self.assertIn("timestamp", response.json)

    def test_registration_and_login(self):
        response = self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.assertEqual(response.status_code, 302)
        response = self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/dashboard").status_code, 200)

    def test_copilot_is_authenticated_persistent_and_grounded(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        self.assertEqual(self.client.get("/copilot").status_code, 200)
        response = self.client.post("/api/copilot/messages", json={"message":"What sales rows are unmapped?"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Sales data quality", response.json["message"])
        self.assertEqual(response.json["provider"], "rule_based")
        page = self.client.get("/copilot")
        self.assertIn(b"What sales rows are unmapped?", page.data)
        other = self.app.test_client()
        other.post("/register", data={"full_name":"Second Manager", "email":"second@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        other.post("/login", data={"email":"second@example.com", "password":"secure-password"})
        other_page = other.get("/copilot")
        self.assertNotIn(b"What sales rows are unmapped?", other_page.data)
        self.assertEqual(self.client.post("/api/copilot/messages", json={"message":" "}).status_code, 400)
        self.assertEqual(self.client.post("/api/copilot/messages", json={"message":"x" * 1001}).status_code, 400)

    def test_copilot_api_requires_csrf(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        self.app.config["WTF_CSRF_ENABLED"] = True
        response = self.client.post("/api/copilot/messages", json={"message":"hello"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("session token", response.json["error"])

    def test_copilot_routes_distinct_intents_with_grounded_results(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        db = sqlite3.connect(self.path)
        warehouse_id = db.execute("SELECT id FROM warehouses LIMIT 1").fetchone()[0]
        now = "2026-10-20T00:00:00+00:00"
        product_id = db.execute("""INSERT INTO products(sku,name,category,description,warehouse_id,purchase_price,selling_price,current_stock,reorder_level,safety_stock,is_active,created_at,updated_at)
            VALUES ('PEPSI-01','Pepsi','Beverages','',?,10,20,7,10,2,1,?,?)""", (warehouse_id, now, now)).lastrowid
        db.execute("INSERT INTO stock_levels(product_id,warehouse_id,on_hand,reserved,updated_at) VALUES (?,?,7,1,?)", (product_id, warehouse_id, now))
        db.execute("""INSERT INTO sales_transactions(transaction_date,invoice,product_id,product_sku,product_name,category,warehouse,quantity,unit_price,purchase_price,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""", ("2026-10-19","INV-1",product_id,"PEPSI-01","Pepsi","Beverages","Primary Warehouse",12,20,10,now))
        db.commit(); db.close()
        decision = {"risk":"Stockout Risk","current_stock":6,"forecast_demand":20,"projected_stock":-14,"action":"BUY","recommended_quantity":18,"purchase_quantity":18,"transfer_quantity":0,"priority":"CRITICAL","reason":"Forecast demand exceeds available stock."}
        forecast = {"demand":20,"daily":0.67,"risk":"Stockout Risk","projected_stock":-14}
        with patch("app.decide_inventory_action", return_value=decision), patch("app.forecast_product", return_value=forecast):
            questions = ["Which products are at risk?", "What is the current stock of Pepsi?", "Which products need restocking?", "What is the demand forecast?", "Which products have the highest sales?", "How much stock should I purchase for Pepsi?"]
            answers = [self.client.post("/api/copilot/messages", json={"message": q}).json["message"] for q in questions]
        self.assertIn("Pepsi", answers[0]); self.assertIn("Stockout Risk", answers[0])
        self.assertIn("7 units on hand (6 sellable", answers[1])
        self.assertIn("BUY 18 units", answers[2])
        self.assertIn("20 units", answers[3]); self.assertIn("forecast", answers[3].lower())
        self.assertIn("12 units", answers[4])
        self.assertIn("recommended action: BUY", answers[5])
        self.assertEqual(len(set(answers)), len(answers))

    def test_copilot_unknown_and_missing_data_are_explicit(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        unknown = self.client.post("/api/copilot/messages", json={"message":"Can you write a poem about the moon?"}).json["message"]
        missing = self.client.post("/api/copilot/messages", json={"message":"What is the demand forecast?"}).json["message"]
        self.assertIn("I can answer questions", unknown)
        self.assertIn("no active products", missing.lower())
        self.assertNotEqual(unknown, missing)

    def test_logout_is_post_only_and_login_next_is_local(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        self.assertEqual(self.client.get("/logout").status_code, 405)
        response = self.client.post("/logout")
        self.assertEqual(response.status_code, 302)
        response = self.client.post("/login?next=https://evil.example", data={"email":"manager@example.com", "password":"secure-password"})
        self.assertEqual(response.headers["Location"], "/dashboard")

    def test_product_creation_and_movements_keep_stock_ledger_in_sync(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        db = sqlite3.connect(self.path)
        warehouse_id = db.execute("SELECT id FROM warehouses LIMIT 1").fetchone()[0]
        db.close()
        response = self.client.post("/inventory/new", data={
            "sku":"LEDGER-01", "name":"Ledger Test Item", "category":"Test",
            "description":"", "warehouse_id":warehouse_id, "supplier_id":0,
            "purchase_price":"2", "selling_price":"3", "current_stock":10,
            "reorder_level":2, "safety_stock":0, "expiry_date":"",
        })
        self.assertEqual(response.status_code, 302)
        db = sqlite3.connect(self.path)
        product_id = db.execute("SELECT id FROM products WHERE sku='LEDGER-01'").fetchone()[0]
        self.assertEqual(db.execute("SELECT on_hand FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouse_id)).fetchone()[0], 10)
        db.close()
        self.client.post(f"/inventory/{product_id}/movement", data={"movement_type":"sale", "quantity":11, "reference":"", "notes":""})
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT current_stock FROM products WHERE id=?", (product_id,)).fetchone()[0], 10)
        db.close()
        self.client.post(f"/inventory/{product_id}/movement", data={"movement_type":"receipt", "quantity":5, "reference":"PO-1", "notes":"restock"})
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT current_stock FROM products WHERE id=?", (product_id,)).fetchone()[0], 15)
        self.assertEqual(db.execute("SELECT on_hand FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouse_id)).fetchone()[0], 15)
        destination_id = db.execute("SELECT id FROM warehouses WHERE id != ? LIMIT 1", (warehouse_id,)).fetchone()[0]
        db.close()
        self.client.post("/transfers", data={"product_id":product_id, "from_warehouse_id":warehouse_id, "to_warehouse_id":destination_id, "quantity":4, "notes":"test transfer"})
        db = sqlite3.connect(self.path)
        transfer_id = db.execute("SELECT id FROM warehouse_transfers WHERE product_id=?", (product_id,)).fetchone()[0]
        db.close()
        self.client.post(f"/transfers/{transfer_id}/approved")
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT reserved FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouse_id)).fetchone()[0], 4)
        self.assertEqual(db.execute("SELECT on_hand FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouse_id)).fetchone()[0], 15)
        db.close()
        self.client.post(f"/transfers/{transfer_id}/in_transit")
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT reserved FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouse_id)).fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT on_hand FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouse_id)).fetchone()[0], 11)
        db.close()
        self.client.post(f"/transfers/{transfer_id}/completed")
        self.client.post(f"/transfers/{transfer_id}/completed")
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT current_stock FROM products WHERE id=?", (product_id,)).fetchone()[0], 11)
        self.assertEqual(db.execute("SELECT on_hand FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouse_id)).fetchone()[0], 11)
        self.assertEqual(db.execute("SELECT on_hand FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, destination_id)).fetchone()[0], 4)
        self.assertEqual(db.execute("SELECT dispatched_quantity,received_quantity FROM warehouse_transfers WHERE id=?", (transfer_id,)).fetchone(), (4, 4))
        db.close()

    def test_dashboard_valuation_uses_sellable_stock_in_every_warehouse(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        db = sqlite3.connect(self.path)
        warehouses = [row[0] for row in db.execute("SELECT id FROM warehouses ORDER BY id LIMIT 2")]
        now = "2026-10-20T00:00:00+00:00"
        product_id = db.execute("""INSERT INTO products(sku,name,category,description,warehouse_id,purchase_price,selling_price,current_stock,reorder_level,safety_stock,is_active,created_at,updated_at)
            VALUES ('VALUE-01','Valuation item','Test','',?,2,4,10,1,0,1,?,?)""", (warehouses[0], now, now)).lastrowid
        db.execute("INSERT INTO stock_levels(product_id,warehouse_id,on_hand,reserved,damaged,expired,updated_at) VALUES (?,?,10,2,1,1,?)", (product_id, warehouses[0], now))
        db.execute("INSERT INTO stock_levels(product_id,warehouse_id,on_hand,reserved,damaged,expired,updated_at) VALUES (?,?,5,0,0,0,?)", (product_id, warehouses[1], now))
        db.commit(); db.close()
        from services.inventory import dashboard_inventory_metrics
        with self.app.app_context():
            metrics = dashboard_inventory_metrics()
        self.assertEqual(metrics["products"], 1)
        self.assertEqual(metrics["units"], 11)
        self.assertEqual(metrics["inventory_value"], 22)
        page = self.client.get("/inventory/valuation")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Inventory valuation", page.data)

    def test_forecast_page_loads_saved_comparison_without_retraining(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        db = sqlite3.connect(self.path)
        now = "2026-10-20T00:00:00+00:00"
        metrics = {"selected_model":"Random Forest", "best_model":{"name":"Random Forest"}, "test_rows":3,
                   "test_start":"2026-10-01", "test_end":"2026-10-03", "all_models":[
                       {"name":"Random Forest","mae":1.0,"rmse":1.2,"wape":10.0,"bias":0.0,"r2":0.5,"cv_mae":1.1},
                       {"name":"Weekly Naive Baseline","mae":2.0,"rmse":2.2,"wape":20.0,"bias":1.0,"r2":0.1,"status":"Baseline"}]}
        db.execute("INSERT INTO ml_runs(run_type,model_name,metrics_json,created_at) VALUES('forecast','Random Forest',?,?)", (json.dumps(metrics), now))
        db.commit(); db.close()
        page = self.client.get("/forecast")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Selected Production Model: Random Forest", page.data)
        self.assertIn(b"Weekly Naive Baseline", page.data)
        self.assertIn(b"2026-10-01", page.data)

    def test_transfer_validation_and_approved_cancellation_release_reservation(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        db = sqlite3.connect(self.path)
        warehouses = [row[0] for row in db.execute("SELECT id FROM warehouses ORDER BY id LIMIT 2")]
        now = "2026-10-20T00:00:00+00:00"
        product_id = db.execute("""INSERT INTO products(sku,name,category,description,warehouse_id,purchase_price,selling_price,current_stock,reorder_level,safety_stock,is_active,created_at,updated_at)
            VALUES ('TRANSFER-01','Transfer item','Test','',?,2,4,5,1,0,1,?,?)""", (warehouses[0], now, now)).lastrowid
        db.execute("INSERT INTO stock_levels(product_id,warehouse_id,on_hand,reserved,updated_at) VALUES (?,?,5,0,?)", (product_id, warehouses[0], now))
        db.commit(); db.close()
        base = {"product_id":product_id,"from_warehouse_id":warehouses[0],"to_warehouse_id":warehouses[1],"notes":"test"}
        self.client.post("/transfers", data={**base,"quantity":6})
        self.client.post("/transfers", data={**base,"to_warehouse_id":warehouses[0],"quantity":2})
        self.client.post("/transfers", data={**base,"quantity":0})
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM warehouse_transfers").fetchone()[0], 0)
        db.close()
        self.client.post("/transfers", data={**base,"quantity":3})
        db = sqlite3.connect(self.path)
        transfer_id = db.execute("SELECT id FROM warehouse_transfers").fetchone()[0]
        db.close()
        self.client.post(f"/transfers/{transfer_id}/approved")
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT reserved FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouses[0])).fetchone()[0], 3)
        db.close()
        self.client.post(f"/transfers/{transfer_id}/cancelled")
        self.client.post(f"/transfers/{transfer_id}/cancelled")
        db = sqlite3.connect(self.path)
        self.assertEqual(db.execute("SELECT on_hand,reserved FROM stock_levels WHERE product_id=? AND warehouse_id=?", (product_id, warehouses[0])).fetchone(), (5,0))
        self.assertEqual(db.execute("SELECT status FROM warehouse_transfers WHERE id=?", (transfer_id,)).fetchone()[0], "cancelled")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM inventory_movements WHERE movement_type LIKE 'transfer_%'").fetchone()[0], 0)
        db.close()

    def test_movement_review_requires_stock_and_sufficient_mapped_history(self):
        self.client.post("/register", data={"full_name":"Retail Manager", "email":"manager@example.com", "password":"secure-password", "confirm_password":"secure-password"})
        self.client.post("/login", data={"email":"manager@example.com", "password":"secure-password"})
        db = sqlite3.connect(self.path)
        warehouse_id = db.execute("SELECT id FROM warehouses LIMIT 1").fetchone()[0]
        now = "2026-10-20T00:00:00+00:00"
        product_id = db.execute("""INSERT INTO products(sku,name,category,description,warehouse_id,purchase_price,selling_price,current_stock,reorder_level,safety_stock,is_active,created_at,updated_at)
            VALUES ('MOVE-01','Movement item','Test','',?,5,10,12,1,0,1,?,?)""", (warehouse_id, now, now)).lastrowid
        db.execute("INSERT INTO stock_levels(product_id,warehouse_id,on_hand,updated_at) VALUES (?,?,12,?)", (product_id, warehouse_id, now))
        for day, invoice in [("2025-01-01","M-1"),("2025-05-01","M-2")]:
            db.execute("""INSERT INTO sales_transactions(transaction_date,invoice,product_id,product_sku,product_name,category,warehouse,warehouse_id,quantity,unit_price,purchase_price,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (day,invoice,product_id,"MOVE-01","Movement item","Test","Primary Warehouse",warehouse_id,1,10,5,now))
        db.commit(); db.close()
        from services.dead_stock import analyze_inventory_movement
        with self.app.app_context():
            rows = analyze_inventory_movement()
        result = next(row for row in rows if row["product_id"] == product_id)
        self.assertEqual(result["movement_class"], "Potential dead stock")
        self.assertEqual(result["sellable_stock"], 12)
        page = self.client.get("/dead-stock")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Movement item", page.data)
        self.assertIn(b"Potential dead stock", page.data)
