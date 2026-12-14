import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from decimal import Decimal
from test_pipeline import ROOT, module
from datetime import date
import json
import sys
import numpy as np
import sklearn
from unittest.mock import Mock

@unittest.skipUnless(
    os.getenv("RUN_POSTGRES_TESTS") == "1",
    "Set RUN_POSTGRES_TESTS=1 to run PostgreSQL integration tests",
)
class PostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql

        self.psycopg = psycopg
        self.sql = sql
        self.loader = module("load_postgres")
        self.transformer = module("transform_postgres")
        self.analytics = module("customer_analytics")
        with patch.dict(
            sys.modules,
            {"customer_analytics": self.analytics},
        ):
            self.scorer = module("score_customers")
        self.training = module("customer_training")
        self.real_connect = psycopg.connect

        self.schema = "test_" + uuid4().hex

        with self.real_connect() as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(
                    sql.Identifier(self.schema)
                )
            )

        self.addCleanup(self.remove_schema)

        self.directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.directory.cleanup)
        self.csv_path = Path(self.directory.name) / "orders.csv"

        self.rows = [
            [2, "100", "A", "Gift", "2",
             "2010-12-01 08:26:00", "2.5499999999999998", "", "UK"],

            [3, "100", "B", "Gift", "3",
             "2010-12-01 08:26:00", "1.25", "42", "UK"],

            [4, "101", "C", "Gift", "-1",
             "2010-12-01 08:26:00", "2.50", "42", "UK"],

            [5, "102", "D", "Gift", "1",
             "2010-12-01 08:26:00", "1.255", "42", "UK"],
        ]

        self.write_csv(self.rows)

    def remove_schema(self):
        with self.real_connect() as connection:
            connection.execute(
                self.sql.SQL("DROP SCHEMA {} CASCADE").format(
                    self.sql.Identifier(self.schema)
                )
            )

    def connect_to_test_schema(self, *args, **kwargs):
        kwargs["options"] = f"-c search_path={self.schema},pg_catalog"
        return self.real_connect(*args, **kwargs)

    def write_csv(self, rows):
        with self.csv_path.open(
            "w", newline="", encoding="utf-8"
        ) as file:
            writer = csv.writer(file)
            writer.writerow(self.loader.EXPECTED_HEADERS)
            writer.writerows(rows)

    def load(self):
        with patch.object(self.loader, "CSV_PATH", self.csv_path):
            with patch.object(
                self.psycopg,
                "connect",
                side_effect=self.connect_to_test_schema,
            ):
                self.loader.main()

    def transform(self):
        with patch.object(
            self.psycopg,
            "connect",
            side_effect=self.connect_to_test_schema,
        ):
            self.transformer.main()

    def query(self, statement):
        with self.connect_to_test_schema() as connection:
            return connection.execute(statement).fetchall()

    def snapshot(self):
        return {
            table: self.query(
                f"SELECT * FROM {table} ORDER BY 1"
            )
            for table in (
                "raw_orders",
                "staging_orders",
                "rejected_orders",
                "daily_sales",
            )
        }

    def test_load_transform_and_rerun(self):
        previous = None

        for _ in range(2):
            self.load()
            self.transform()

            self.assertEqual(
                self.query("SELECT COUNT(*) FROM raw_orders"),
                [(4,)],
            )
            self.assertEqual(
                self.query("SELECT COUNT(*) FROM staging_orders"),
                [(2,)],
            )
            self.assertEqual(
                self.query("SELECT COUNT(*) FROM rejected_orders"),
                [(2,)],
            )

            # 2 × 255 pence + 3 × 125 pence = 885 pence.
            self.assertEqual(
                self.query("""
                    SELECT order_count, line_item_count,
                           units_sold, gross_sales_pence
                    FROM daily_sales
                """),
                [(1, 2, 5, 885)],
            )
            self.assertEqual(
                self.query("""
                    SELECT customer_id
                    FROM staging_orders
                    WHERE source_row = 2
                """),
                [(None,)],
            )

            current = self.snapshot()
            if previous is not None:
                self.assertEqual(current, previous)
            previous = current

    def test_failed_load_preserves_previous_raw_data(self):
        self.load()
        before = self.query(
            "SELECT * FROM raw_orders ORDER BY source_row"
        )

        # Duplicate primary key makes COPY fail after TRUNCATE.
        self.write_csv(self.rows + [self.rows[0]])

        with self.assertRaises(self.psycopg.errors.UniqueViolation):
            self.load()

        self.assertEqual(
            self.query("SELECT * FROM raw_orders ORDER BY source_row"),
            before,
        )

    def test_failed_validation_rolls_back_outputs(self):
        self.load()
        self.transform()
        before = self.snapshot()
        real_validate = self.transformer.validate

        cases = [
            (
                "DELETE FROM staging_orders WHERE source_row = 2",
                "Counts do not balance",
            ),
            (
                "UPDATE rejected_orders SET source_row = 999 "
                "WHERE source_row = 4",
                "Source-row routing failed",
            ),
            (
                "UPDATE daily_sales SET gross_sales_pence = 0",
                "Daily sales validation failed",
            ),
        ]

        for statement, expected_error in cases:
            with self.subTest(statement=statement):
                def corrupt_then_validate(cursor):
                    cursor.execute(statement)
                    return real_validate(cursor)

                with patch.object(
                    self.transformer,
                    "validate",
                    side_effect=corrupt_then_validate,
                ):
                    with self.assertRaisesRegex(
                        ValueError, expected_error
                    ):
                        self.transform()

                self.assertEqual(self.snapshot(), before)

    def build_customer_analytics(self):
        with patch.object(
            self.psycopg,
            "connect",
            side_effect=self.connect_to_test_schema,
        ):
            self.analytics.main()

    def prepare_customer_fixture(self):
        # Add another purchase for customer 42 and a new customer 77.
        extra_rows = [
            [6, "200", "E", "Gift", "1",
             "2010-12-02 10:00:00", "5.00", "42", "UK"],

            [7, "201", "F", "Gift", "2",
             "2010-12-02 11:00:00", "3.00", "77", "UK"],
        ]

        self.write_csv(self.rows + extra_rows)
        self.load()
        self.transform()

    def customer_snapshot(self):
        return self.query("""
            SELECT *
            FROM customer_analytics
            ORDER BY customer_id
        """)

    def test_customer_analytics_values_and_rerun(self):
        self.prepare_customer_fixture()

        previous = None

        for _ in range(2):
            self.build_customer_analytics()

            actual = self.query("""
                SELECT
                    customer_id,
                    snapshot_date::TEXT,
                    order_count,
                    line_item_count,
                    units_purchased,
                    total_spend_pence,
                    average_order_value_pence,
                    first_purchase_date::TEXT,
                    last_purchase_date::TEXT,
                    recency_days,
                    observed_customer_age_days,
                    is_repeat_customer
                FROM customer_analytics
                ORDER BY customer_id
            """)

            self.assertEqual(
                actual,
                [
                    (
                        "42", "2010-12-03",
                        2, 2, 4, 875, Decimal("437.50"),
                        "2010-12-01", "2010-12-02",
                        1, 2, True,
                    ),
                    (
                        "77", "2010-12-03",
                        1, 1, 2, 600, Decimal("600.00"),
                        "2010-12-02", "2010-12-02",
                        1, 1, False,
                    ),
                ],
            )

            current = self.customer_snapshot()

            if previous is not None:
                self.assertEqual(current, previous)

            previous = current

    def test_customer_validation_failure_restores_previous_table(self):
        self.prepare_customer_fixture()
        self.build_customer_analytics()

        before = self.customer_snapshot()
        real_validate = self.analytics.validate

        cases = [
            (
                "DELETE FROM customer_analytics "
                "WHERE customer_id = '77'",
                "Customer coverage failed",
            ),
            (
                "UPDATE customer_analytics "
                "SET total_spend_pence = total_spend_pence + 1 "
                "WHERE customer_id = '42'",
                "Customer purchase metrics failed",
            ),
            (
                "UPDATE customer_analytics "
                "SET recency_days = recency_days + 1 "
                "WHERE customer_id = '42'",
                "Derived customer metrics failed",
            ),
        ]

        for statement, expected_error in cases:
            with self.subTest(statement=statement):
                def corrupt_then_validate(cursor):
                    cursor.execute(statement)
                    return real_validate(cursor)

                with patch.object(
                    self.analytics,
                    "validate",
                    side_effect=corrupt_then_validate,
                ):
                    with self.assertRaisesRegex(
                        ValueError, expected_error
                    ):
                        self.build_customer_analytics()

                self.assertEqual(
                    self.customer_snapshot(),
                    before,
                )

    def prepare_training_fixture(self):
        rows = [
            # Two lines from one historical invoice for customer 42.
            [10, "300", "A", "Gift", "2",
             "2011-04-30 10:00:00", "2.00", "42", "UK"],

            [11, "300", "B", "Gift", "1",
             "2011-04-30 10:00:00", "3.00", "42", "UK"],

            # On the snapshot date: label only, never a feature.
            [12, "301", "C", "Gift", "1",
             "2011-05-01 10:00:00", "100.00", "42", "UK"],

            # Customer 77 has a historical purchase.
            [13, "302", "D", "Gift", "1",
             "2011-04-20 10:00:00", "5.00", "77", "UK"],

            # Exactly at the exclusive end: NOT a positive label.
            [14, "303", "E", "Gift", "1",
             "2011-05-31 10:00:00", "8.00", "77", "UK"],

            # Customer 88 has a historical purchase.
            [15, "304", "F", "Gift", "1",
             "2011-04-25 10:00:00", "6.00", "88", "UK"],

            # Last included day: a positive label.
            [16, "305", "G", "Gift", "1",
             "2011-05-30 10:00:00", "9.00", "88", "UK"],

            # Future-only customer: excluded from training.
            [17, "306", "H", "Gift", "1",
             "2011-05-10 10:00:00", "7.00", "99", "UK"],

            # Unidentified historical customer: excluded.
            [18, "307", "I", "Gift", "1",
             "2011-04-29 10:00:00", "4.00", "", "UK"],
        ]

        self.write_csv(rows)
        self.load()
        self.transform()

    def build_customer_training(self, snapshot_date=date(2011, 5, 1)):
        with patch.object(
            self.psycopg,
            "connect",
            side_effect=self.connect_to_test_schema,
        ):
            self.training.main(snapshot_date)

    def training_snapshot(self):
        return self.query("""
            SELECT *
            FROM customer_training
            ORDER BY snapshot_date, customer_id
        """)

    def test_training_boundaries_features_and_rerun(self):
        self.prepare_training_fixture()
        previous = None

        for _ in range(2):
            self.build_customer_training()

            actual = self.query("""
                SELECT
                    customer_id,
                    snapshot_date::TEXT,
                    order_count,
                    total_spend_pence,
                    recency_days,
                    observed_customer_age_days,
                    purchased_next_30_days
                FROM customer_training
                ORDER BY customer_id
            """)

            self.assertEqual(
                actual,
                [
                    ("42", "2011-05-01", 1, 700, 1, 1, 1),
                    ("77", "2011-05-01", 1, 500, 11, 11, 0),
                    ("88", "2011-05-01", 1, 600, 6, 6, 1),
                ],
            )

            current = self.training_snapshot()
            if previous is not None:
                self.assertEqual(current, previous)
            previous = current

    def test_training_rejects_incomplete_future_window(self):
        self.prepare_training_fixture()
        self.build_customer_training()
        before = self.training_snapshot()

        # June 1 needs observations through June 30.
        # This fixture ends on May 31.
        with self.assertRaisesRegex(
            ValueError, "Insufficient future coverage"
        ):
            self.build_customer_training(date(2011, 6, 1))

        self.assertEqual(self.training_snapshot(), before)

    def test_training_validation_failure_rolls_back(self):
        self.prepare_training_fixture()
        self.build_customer_training()

        before = self.training_snapshot()
        real_validate = self.training.validate

        cases = [
            "DELETE FROM customer_training WHERE customer_id = '77'",
            """
            UPDATE customer_training
            SET total_spend_pence = total_spend_pence + 1
            WHERE customer_id = '42'
            """,
            """
            UPDATE customer_training
            SET purchased_next_30_days = 0
            WHERE customer_id = '42'
            """,
        ]

        for statement in cases:
            with self.subTest(statement=statement):
                def corrupt_then_validate(cursor, snapshot_date):
                    cursor.execute(statement)
                    return real_validate(cursor, snapshot_date)

                with patch.object(
                    self.training,
                    "validate",
                    side_effect=corrupt_then_validate,
                ):
                    with self.assertRaisesRegex(
                        ValueError, "Training validation failed"
                    ):
                        self.build_customer_training()

                self.assertEqual(self.training_snapshot(), before)

    def prepare_scoring_fixture(self):
        # Existing fixture creates customers 42 and 77.
        # Its analytics snapshot is December 3, 2010.
        self.prepare_customer_fixture()
        self.build_customer_analytics()

        self.scoring_run_id = "test_scoring_run"

        # Fixed probabilities make the expected results predictable.
        self.scoring_model = Mock()
        self.scoring_model.predict_proba.return_value = np.array([
            [0.20, 0.80],  # Customer 42: predicts purchase.
            [0.75, 0.25],  # Customer 77: predicts no purchase.
        ])

        self.scoring_report = {
            "evaluation_snapshot": "2010-11-01",
        }

    def run_scoring(self):
        with patch.object(
            self.scorer,
            "load_model",
            return_value=(
                self.scoring_model,
                self.scoring_report,
                0.50,
            ),
        ):
            with patch.object(
                self.psycopg,
                "connect",
                side_effect=self.connect_to_test_schema,
            ):
                self.scorer.main(self.scoring_run_id)

    def prediction_snapshot(self):
        # Exclude scored_at: a successful rerun updates that timestamp.
        return self.query("""
            SELECT
                customer_id,
                snapshot_date,
                model_run_id,
                purchase_probability,
                threshold,
                predicted_purchase
            FROM customer_predictions
            ORDER BY snapshot_date, model_run_id, customer_id
        """)

    def test_scoring_values_and_rerun(self):
        self.prepare_scoring_fixture()

        expected = [
            (
                "42",
                date(2010, 12, 3),
                self.scoring_run_id,
                0.80,
                0.50,
                True,
            ),
            (
                "77",
                date(2010, 12, 3),
                self.scoring_run_id,
                0.25,
                0.50,
                False,
            ),
        ]

        for _ in range(2):
            self.run_scoring()

            # Exact rows prove coverage, values, and no duplicates.
            self.assertEqual(
                self.prediction_snapshot(),
                expected,
            )

            # Check the actual feature matrix sent to the model.
            actual_features = (
                self.scoring_model.predict_proba.call_args.args[0]
            )

            np.testing.assert_allclose(
                actual_features,
                [
                    [2, 875, 1, 2],  # Customer 42.
                    [1, 600, 1, 1],  # Customer 77.
                ],
            )

    def test_scoring_rejects_wrong_feature_order(self):
        run_id = "wrong_feature_order"
        artifact_dir = Path(self.directory.name) / "artifacts"
        run_dir = artifact_dir / run_id
        run_dir.mkdir(parents=True)

        report = {
            "run_id": run_id,
            "features": list(reversed(self.scorer.FEATURES)),
            "target": "purchased_next_30_days",
            "threshold": 0.50,
            "versions": {
                "scikit_learn": sklearn.__version__,
            },
        }

        (run_dir / "customer_purchase_report.json").write_text(
            json.dumps(report),
            encoding="utf-8",
        )

        with patch.object(
            self.scorer, "ARTIFACT_DIR", artifact_dir
        ):
            with patch.object(
                self.scorer.joblib, "load"
            ) as load_file:
                with self.assertRaisesRegex(
                    ValueError,
                    "Model feature names or order do not match",
                ):
                    self.scorer.load_model(run_id)

                # Reject the metadata before loading a model file.
                load_file.assert_not_called()

    def test_failed_scoring_validation_restores_predictions(self):
        self.prepare_scoring_fixture()
        self.run_scoring()

        # Include scored_at here: rollback must preserve everything.
        before = self.query("""
            SELECT *
            FROM customer_predictions
            ORDER BY snapshot_date, model_run_id, customer_id
        """)

        real_validate = self.scorer.validate_predictions

        def corrupt_then_validate(
            cursor, snapshot_date, run_id, records
        ):
            # Delete a freshly inserted prediction.
            cursor.execute(
                """
                DELETE FROM customer_predictions
                WHERE snapshot_date = %s
                  AND model_run_id = %s
                  AND customer_id = %s;
                """,
                (snapshot_date, run_id, "77"),
            )

            return real_validate(
                cursor, snapshot_date, run_id, records
            )

        with patch.object(
            self.scorer,
            "validate_predictions",
            side_effect=corrupt_then_validate,
        ):
            with self.assertRaisesRegex(
                ValueError,
                "Saved predictions do not match output",
            ):
                self.run_scoring()

        after = self.query("""
            SELECT *
            FROM customer_predictions
            ORDER BY snapshot_date, model_run_id, customer_id
        """)

        self.assertEqual(after, before)

if __name__ == "__main__":
    unittest.main()
