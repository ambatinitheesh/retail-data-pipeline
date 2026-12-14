import json
import tempfile
import unittest
from pathlib import Path

import joblib
import numpy as np

from test_pipeline import module


training = module("train_customer_model")


class CustomerModelTests(unittest.TestCase):
    def test_metrics_match_known_predictions(self):
        # At threshold 0.5: one TN, one FP, one FN, one TP.
        actual = np.array([0, 0, 1, 1])
        probabilities = np.array([0.1, 0.8, 0.4, 0.9])

        metrics = training.report_metrics(
            "Test fixture", actual, probabilities
        )

        self.assertAlmostEqual(metrics["accuracy"], 0.5)
        self.assertAlmostEqual(metrics["precision"], 0.5)
        self.assertAlmostEqual(metrics["recall"], 0.5)
        self.assertAlmostEqual(metrics["roc_auc"], 0.75)
        self.assertAlmostEqual(
            metrics["average_precision"], 5 / 6
        )
        self.assertEqual(
            metrics["confusion_matrix"],
            {
                "true_negatives": 1,
                "false_positives": 1,
                "false_negatives": 1,
                "true_positives": 1,
            },
        )

    def test_saved_pipeline_preserves_predictions_and_report(self):
        X_train = np.array([
            [1, 100, 20, 30],
            [1, 200, 15, 25],
            [2, 400, 5, 30],
            [4, 900, 1, 40],
        ], dtype=float)
        y_train = np.array([0, 0, 1, 1])

        X_evaluation = np.array([
            [1, 150, 18, 28],
            [3, 700, 2, 35],
        ], dtype=float)

        model = training.build_model()
        model.fit(X_train, y_train)

        # The scaler must learn from training rows.
        np.testing.assert_allclose(
            model.named_steps["scale"].mean_,
            X_train.mean(axis=0),
        )

        before = model.predict_proba(X_evaluation)

        # Predicting must not refit the scaler on evaluation rows.
        np.testing.assert_allclose(
            model.named_steps["scale"].mean_,
            X_train.mean(axis=0),
        )

        report = {
            "features": list(training.FEATURES),
            "threshold": training.THRESHOLD,
        }

        with tempfile.TemporaryDirectory() as directory:
            run_dir = training.save_experiment(
                model, report, Path(directory)
            )

            restored = joblib.load(
                run_dir / "customer_purchase_model.joblib"
            )
            after = restored.predict_proba(X_evaluation)

            np.testing.assert_allclose(before, after)

            saved_report = json.loads(
                (run_dir / "customer_purchase_report.json")
                .read_text(encoding="utf-8")
            )

            self.assertEqual(
                saved_report["features"], list(training.FEATURES)
            )
            self.assertEqual(
                saved_report["threshold"], training.THRESHOLD
            )
            self.assertEqual(saved_report["run_id"], run_dir.name)


if __name__ == "__main__":
    unittest.main()