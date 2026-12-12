"""Load the CSV into a local SQLite database, preserving source fields as text."""
import csv
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(csv_path, database):
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN")
        connection.execute("DROP TABLE IF EXISTS raw_orders")
        connection.execute('''CREATE TABLE raw_orders (
            SourceRow INTEGER PRIMARY KEY, InvoiceNo TEXT, StockCode TEXT,
            Description TEXT, Quantity TEXT, InvoiceDate TEXT,
            UnitPrice TEXT, CustomerID TEXT, Country TEXT)''')
        with csv_path.open(newline="", encoding="utf-8") as stream:
            reader = csv.reader(stream)
            expected = ["SourceRow", "InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate", "UnitPrice", "CustomerID", "Country"]
            if next(reader) != expected:
                raise ValueError("CSV columns do not match the raw schema")
            connection.executemany("INSERT INTO raw_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", reader)
        count = connection.execute("SELECT COUNT(*), COUNT(DISTINCT InvoiceNo) FROM raw_orders").fetchone()
    return count


if __name__ == "__main__":
    counts = load(ROOT / "data/raw/orders_10000.csv", ROOT / "data/warehouse/retail.sqlite")
    print(f"Loaded {counts[0]:,} line items across {counts[1]:,} invoices.")
