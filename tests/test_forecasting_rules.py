import unittest

import numpy as np

from services.forecasting import _calculate_inventory_health, _evaluate_predictions


class ForecastingRulesTestCase(unittest.TestCase):
    def health(self, current, incoming, demand, daily, safety, lead=7, reorder=0):
        return _calculate_inventory_health(
            current_stock=current, incoming_stock=incoming, demand=demand,
            daily_demand=daily, safety_stock=safety, lead_time=lead,
            existing_reorder_level=reorder,
        )

    def test_zero_demand_has_no_reorder_quantity(self):
        result = self.health(0, 0, 0, 0, 0)
        self.assertEqual(result["recommended_stock"], 0)
        self.assertEqual(result["reorder_quantity"], 0)

    def test_high_demand_uses_horizon_target_and_exposes_inputs(self):
        result = self.health(0, 0, 300, 10, 20, lead=7)
        self.assertEqual(result["lead_time_demand"], 70)
        self.assertEqual(result["reorder_point"], 70 + 20)
        self.assertEqual(result["recommended_stock"], 320)
        self.assertEqual(result["reorder_quantity"], 320)

    def test_stock_above_target_and_incoming_stock_prevent_reorder(self):
        above = self.health(100, 0, 30, 1, 10)
        inbound = self.health(5, 20, 20, 1, 5)
        self.assertEqual(above["reorder_quantity"], 0)
        self.assertEqual(inbound["inventory_position"], 25)
        self.assertEqual(inbound["reorder_quantity"], 0)

    def test_percentage_metrics_are_undefined_when_actual_total_is_zero(self):
        metrics = _evaluate_predictions(np.array([0.0, 0.0]), np.array([0.0, 2.0]))
        self.assertIsNone(metrics["wape"])
        self.assertIsNone(metrics["bias"])
        self.assertIsNone(metrics["r2"])


if __name__ == "__main__":
    unittest.main()
