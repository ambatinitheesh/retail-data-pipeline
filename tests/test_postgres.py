import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from decimal import Decimal
from test_pipeline import ROOT, module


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


if __name__ == "__main__":
    unittest.main()