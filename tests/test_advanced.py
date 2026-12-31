import os
import sqlite3
import tempfile
import unittest

from app import create_app
from services.advanced import (
    run_association,
    run_classification,
    run_q_learning,
    run_segmentation,
)


class AdvancedAnalysisTestCase(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.environ["DATABASE_PATH"] = self.path
        os.environ["SECRET_KEY"] = "advanced-analysis-test-secret-key-32-chars"
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.client = self.app.test_client()

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)
        os.environ.pop("DATABASE_PATH", None)

    def _insert_transactions(self, rows):
        db = sqlite3.connect(self.path)
        try:
            db.executemany(
                """INSERT INTO sales_transactions
                   (transaction_date, invoice, product_sku, product_name,
                    category, warehouse, quantity, unit_price, purchase_price,
                    discount, promotion, is_holiday, customer_rating, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
            db.commit()
        finally:
            db.close()

    def _usable_transactions(self):
        rows = []
        # Ten recurring two-product baskets make pair rules discoverable.
        for invoice_index in range(10):
            for name, sku, quantity in (
                ("Coffee", "SKU-A", invoice_index + 1),
                ("Tea", "SKU-B", invoice_index + 2),
            ):
                rows.append(
                    (
                        "2026-01-01", f"PAIR-{invoice_index}", sku, name,
                        "Grocery", "Main", quantity, 5 + invoice_index,
                        2, 0.05, invoice_index % 2, 0, 4.0, "2026-01-01",
                    )
                )
        for invoice_index in range(10):
            rows.append(
                (
                    "2026-01-02", f"SINGLE-{invoice_index}", "SKU-C",
                    "Rice", "Grocery", "Main", invoice_index + 3,
                    10 + invoice_index, 4, 0.1, 0, invoice_index % 2,
                    3.5, "2026-01-02",
                )
            )
        return rows

    def _login(self):
        self.client.post(
            "/register",
            data={
                "full_name": "Analysis User",
                "email": "analysis@example.com",
                "password": "secure-analysis-password",
                "confirm_password": "secure-analysis-password",
            },
        )
        response = self.client.post(
            "/login",
            data={"email": "analysis@example.com", "password": "secure-analysis-password"},
        )
        self.assertEqual(response.status_code, 302)

    def test_empty_dataset_is_reported_by_all_modules_and_routes(self):
        with self.app.app_context():
            runners = (
                run_segmentation,
                run_classification,
                run_association,
                run_q_learning,
            )
            for runner in runners:
                with self.subTest(runner=runner.__name__):
                    with self.assertRaisesRegex(ValueError, "No imported sales data"):
                        runner()

        self._login()
        self.assertEqual(self.client.get("/analytics").status_code, 200)
        for module in ("segmentation", "classification", "association", "q_learning"):
            with self.subTest(module=module):
                response = self.client.post(f"/advanced/{module}")
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["Location"], "/analytics")
                page = self.client.get("/analytics")
                self.assertEqual(page.status_code, 200)
                self.assertIn(b"No imported sales data is available", page.data)

    def test_insufficient_data_is_reported_without_server_error(self):
        self._insert_transactions(self._usable_transactions()[:1])
        with self.app.app_context():
            for runner in (
                run_segmentation,
                run_classification,
                run_association,
                run_q_learning,
            ):
                with self.subTest(runner=runner.__name__):
                    with self.assertRaises(ValueError):
                        runner()

        self._login()
        for module in ("segmentation", "classification", "association", "q_learning"):
            with self.subTest(module=module):
                response = self.client.post(f"/advanced/{module}")
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.client.get("/analytics").status_code, 200)

    def test_all_modules_run_and_advanced_pages_render_with_normal_data(self):
        self._insert_transactions(self._usable_transactions())
        with self.app.app_context():
            self.assertGreaterEqual(len(run_segmentation()), 3)
            self.assertEqual(len(run_classification()), 3)
            self.assertTrue(run_association())
            simulation = run_q_learning(episodes=5)
            self.assertEqual(len(simulation["rewards"]), 5)
            self.assertEqual(len(simulation["policy"]), 3)

        self._login()
        self.assertEqual(self.client.get("/analytics").status_code, 200)
        for module in ("segmentation", "classification", "association", "q_learning"):
            with self.subTest(module=module):
                response = self.client.post(f"/advanced/{module}")
                self.assertEqual(response.status_code, 200)
                self.assertIn(b"Advanced intelligence", response.data)

    def test_q_learning_rejects_invalid_episode_count(self):
        self._insert_transactions(self._usable_transactions())
        with self.app.app_context():
            with self.assertRaisesRegex(ValueError, "episodes must be a positive integer"):
                run_q_learning(episodes=0)


if __name__ == "__main__":
    unittest.main()
