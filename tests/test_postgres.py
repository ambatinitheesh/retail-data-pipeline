import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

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


if __name__ == "__main__":
    unittest.main()