import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from test_pipeline import ROOT, module

pipeline = module("transform")


class TransformationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.directory.cleanup)
        self.database = Path(self.directory.name) / "test.sqlite"
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("""CREATE TABLE raw_orders (
                SourceRow INTEGER PRIMARY KEY, InvoiceNo TEXT, StockCode TEXT,
                Description TEXT, Quantity TEXT, InvoiceDate TEXT,
                UnitPrice TEXT, CustomerID TEXT, Country TEXT)""")
            connection.executemany("INSERT INTO raw_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                (2, "100", "A", "Gift", "2", "2010-12-01 08:26:00", "2.50", "", "UK"),
                (3, "100", "B", "Gift", "3", "2010-12-01 08:26:00", "1.25", "42", "UK"),
                (4, "101", "C", "Gift", "-1", "2010-12-01 08:26:00", "2.50", "42", "UK"),
                (5, "102", "D", "Gift", "1", "2010-12-01 08:26:00", "1.255", "42", "UK"),
            ])

    def test_transformation_and_rerun(self):
        for _ in range(2):
            self.assertEqual(pipeline.transform(self.database), {"raw": 4, "accepted": 2, "rejected": 2})
            with closing(sqlite3.connect(self.database)) as connection:
                self.assertEqual(connection.execute("SELECT * FROM daily_sales").fetchall(),
                                 [("2010-12-01", 1, 2, 5, 875)])
                self.assertIsNone(connection.execute("SELECT customer_id FROM staging_orders WHERE source_row = 2").fetchone()[0])

    def test_failed_checks_and_sql_restore_previous_tables(self):
        pipeline.transform(self.database)
        corruptions = [
            ("DELETE FROM staging_orders WHERE source_row = 2;", "Row counts"),
            # Counts still balance, but row 5 is missing and row 4 appears twice.
            ("UPDATE rejected_orders SET SourceRow = 4 WHERE SourceRow = 5;", "SourceRow routing"),
            ("UPDATE rejected_orders SET SourceRow = 999 WHERE SourceRow = 5;", "SourceRow routing"),
            ("UPDATE daily_sales SET gross_sales_pence = 0;", "Daily sales"),
            ("INSERT INTO nonexistent_table VALUES (1);", "no such table"),
        ]
        for corruption, message in corruptions:
            with self.subTest(corruption=corruption):
                script = Path(self.directory.name) / "broken.sql"
                script.write_text(pipeline.SQL_FILE.read_text(encoding="utf-8") + "\n" + corruption, encoding="utf-8")
                with self.assertRaisesRegex((ValueError, sqlite3.OperationalError), message):
                    pipeline.transform(self.database, script)
                with closing(sqlite3.connect(self.database)) as connection:
                    self.assertEqual(connection.execute("SELECT source_row FROM staging_orders ORDER BY source_row").fetchall(), [(2,), (3,)])
                    self.assertEqual(connection.execute("SELECT SourceRow FROM rejected_orders ORDER BY SourceRow").fetchall(), [(4,), (5,)])
                    self.assertEqual(connection.execute("SELECT gross_sales_pence FROM daily_sales").fetchone()[0], 875)


if __name__ == "__main__":
    unittest.main()
