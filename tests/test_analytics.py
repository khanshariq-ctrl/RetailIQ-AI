import os
import sqlite3
import tempfile
import unittest

from app import create_app
from services.analytics import dashboard_analytics


class AnalyticsTestCase(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.environ["DATABASE_PATH"] = self.path
        os.environ["SECRET_KEY"] = "analytics-test-secret-key-32-characters"
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = self.app.test_client()

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)
        os.environ.pop("DATABASE_PATH", None)

    def _insert_transactions(self):
        db = sqlite3.connect(self.path)
        try:
            db.executemany(
                """INSERT INTO sales_transactions
                   (transaction_date, invoice, product_sku, product_name, category,
                    warehouse, quantity, unit_price, purchase_price, discount,
                    returned_quantity, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    ("2026-01-14", "INV-1", "SKU-A", "Coffee", "Grocery", "Main", 10, 10, 4, .1, 2, "2026-01-14"),
                    ("2026-03-03", "INV-2", "SKU-B", "Tea", "Beverages", "Main", 5, 20, 12, 0, 0, "2026-03-03"),
                ],
            )
            db.commit()
        finally:
            db.close()

    def _login(self):
        self.client.post("/register", data={
            "full_name": "Analytics User", "email": "analytics@example.com",
            "password": "secure-analytics-password", "confirm_password": "secure-analytics-password",
        })
        response = self.client.post("/login", data={
            "email": "analytics@example.com", "password": "secure-analytics-password",
        })
        self.assertEqual(response.status_code, 302)

    def test_net_sales_month_fill_and_cost_based_gross_profit(self):
        self._insert_transactions()
        with self.app.app_context():
            result = dashboard_analytics({"date_from": "2026-01-01", "date_to": "2026-03-31"})
        self.assertEqual(result["metrics"]["revenue"], 172)
        self.assertEqual(result["metrics"]["units_sold"], 13)
        self.assertEqual(result["metrics"]["returned_units"], 2)
        self.assertEqual(result["metrics"]["products_sold"], 2)
        self.assertEqual(result["metrics"]["profit"], 80)
        self.assertEqual([item["label"] for item in result["monthly"]], ["Jan 2026", "Feb 2026", "Mar 2026"])
        self.assertEqual(result["monthly"][1]["value"], 0)
        self.assertEqual(result["categories"][0]["label"], "Beverages")
        self.assertTrue(result["cost_data_complete"])

    def test_missing_cost_has_honest_empty_profit_state_on_analytics_page(self):
        self._insert_transactions()
        db = sqlite3.connect(self.path)
        db.execute("UPDATE sales_transactions SET purchase_price=0 WHERE product_sku='SKU-B'")
        db.commit()
        db.close()
        self._login()
        response = self.client.get("/analytics")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"purchase cost is missing on some sold transaction rows", response.data)
        self.assertNotIn(b"id=\"profitChart\"", response.data)
        with self.app.app_context():
            result = dashboard_analytics()
        self.assertFalse(result["cost_data_complete"])
        self.assertIsNone(result["metrics"]["profit"])

    def test_authenticated_analytics_renders_all_available_visuals(self):
        self._insert_transactions()
        self._login()
        response = self.client.get("/analytics")
        self.assertEqual(response.status_code, 200)
        for canvas_id in (b"categoryChart", b"revenueChart", b"productChart", b"profitChart"):
            self.assertIn(canvas_id, response.data)
        self.assertIn(b"Revenue by category", response.data)
        self.assertIn(b"Monthly revenue trend", response.data)
        self.assertIn(b"Top products by revenue", response.data)
        self.assertIn(b"Gross profit by top product", response.data)


if __name__ == "__main__":
    unittest.main()
