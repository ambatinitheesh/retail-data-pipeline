import csv
import os
from pathlib import Path

import psycopg


ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "data/raw/orders_10000.csv"

EXPECTED_HEADERS = [
    "SourceRow",
    "InvoiceNo",
    "StockCode",
    "Description",
    "Quantity",
    "InvoiceDate",
    "UnitPrice",
    "CustomerID",
    "Country",
]


def main():
    if not CSV_PATH.is_file():
        raise FileNotFoundError(
            f"CSV not found: {CSV_PATH}. Run prepare_data.py first."
        )

    with psycopg.connect(
        host=os.environ["PGHOST"],
        port=int(os.environ["PGPORT"]),
        dbname=os.environ["PGDATABASE"],
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        connect_timeout=10,
    ) as connection:

        with connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS raw_orders (
                    source_row INTEGER PRIMARY KEY,
                    invoice_no TEXT,
                    stock_code TEXT,
                    description TEXT,
                    quantity TEXT,
                    invoice_date TEXT,
                    unit_price TEXT,
                    customer_id TEXT,
                    country TEXT
                );
            """)

            with CSV_PATH.open(
                newline="",
                encoding="utf-8",
            ) as file:
                reader = csv.reader(file)
                headers = next(reader, None)

                if headers != EXPECTED_HEADERS:
                    raise ValueError(
                        f"Unexpected CSV headers: {headers}"
                    )

                # Replace the previous raw snapshot on each run.
                cursor.execute("TRUNCATE TABLE raw_orders;")

                loaded_rows = 0

                with cursor.copy("""
                    COPY raw_orders (
                        source_row,
                        invoice_no,
                        stock_code,
                        description,
                        quantity,
                        invoice_date,
                        unit_price,
                        customer_id,
                        country
                    )
                    FROM STDIN
                """) as copy:
                    for row in reader:
                        if len(row) != len(EXPECTED_HEADERS):
                            raise ValueError(
                                f"Wrong column count near CSV line "
                                f"{reader.line_num}"
                            )

                        copy.write_row((int(row[0]), *row[1:]))
                        loaded_rows += 1

                cursor.execute("""
                    SELECT
                        COUNT(*),
                        COUNT(DISTINCT invoice_no)
                    FROM raw_orders;
                """)

                stored_rows, invoices = cursor.fetchone()

                if stored_rows != loaded_rows:
                    raise ValueError(
                        f"Count mismatch: read {loaded_rows}, "
                        f"stored {stored_rows}"
                    )

    # Reaching here means the connection context committed successfully.
    print(
        f"Committed {stored_rows:,} line items "
        f"across {invoices:,} invoices to PostgreSQL."
    )


if __name__ == "__main__":
    main()