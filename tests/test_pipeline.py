import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


prepare = module("prepare_data")
loader = module("load_raw")


class PipelineTests(unittest.TestCase):
    def test_whole_invoices_and_safe_reload(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            csv_path = Path(directory) / "orders.csv"
            rows = [(i, [invoice, "SKU", "Gift", "1", "2010-12-01 08:00:00", "2.50", "", "UK"])
                    for i, invoice in enumerate(["1", "C1", "2", "3", "1"], start=2)]
            self.assertEqual(prepare.write_sample(rows, csv_path, 2), {"invoices": 2, "line_items": 3})
            database = Path(directory) / "retail.sqlite"
            self.assertEqual(loader.load(csv_path, database), (3, 2))
            self.assertEqual(loader.load(csv_path, database), (3, 2))
            original = csv_path.read_bytes()
            with self.assertRaises(ValueError):
                prepare.write_sample(rows, csv_path, 100)
            self.assertEqual(csv_path.read_bytes(), original)
            csv_path.write_text("bad,header\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                loader.load(csv_path, database)
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM raw_orders").fetchone()[0], 3)


if __name__ == "__main__":
    unittest.main()
