"""Transform local retail data, validate the results, then commit or roll back."""
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data/warehouse/retail.sqlite"
SQL_FILE = ROOT / "sql/02_transform.sql"


def validate(connection):
    raw, accepted, rejected = connection.execute("""
        SELECT (SELECT COUNT(*) FROM raw_orders),
               (SELECT COUNT(*) FROM staging_orders),
               (SELECT COUNT(*) FROM rejected_orders)
    """).fetchone()
    if raw != accepted + rejected:
        raise ValueError(
            f"Row counts do not balance: {raw} raw, {accepted} accepted, {rejected} rejected"
        )

    # UNION ALL deliberately preserves duplicates so we can detect them.
    routing_errors = connection.execute("""
        WITH destinations AS (
            SELECT source_row FROM staging_orders
            UNION ALL
            SELECT SourceRow FROM rejected_orders
        ), problems AS (
            SELECT r.SourceRow
            FROM raw_orders AS r
            LEFT JOIN destinations AS d ON d.source_row = r.SourceRow
            GROUP BY r.SourceRow
            HAVING COUNT(d.source_row) != 1
            UNION ALL
            SELECT d.source_row
            FROM destinations AS d
            LEFT JOIN raw_orders AS r ON r.SourceRow = d.source_row
            WHERE r.SourceRow IS NULL
        )
        SELECT COUNT(*) FROM problems
    """).fetchone()[0]
    if routing_errors:
        raise ValueError(f"SourceRow routing failed: {routing_errors} problem IDs/rows")

    # Compare every daily summary with its accepted source lines, in both directions.
    summary_errors = connection.execute("""
        WITH expected AS (
            SELECT sale_date, COUNT(DISTINCT invoice_no), COUNT(*),
                   SUM(quantity), SUM(quantity * unit_price_pence)
            FROM staging_orders GROUP BY sale_date
        ), missing AS (
            SELECT * FROM expected EXCEPT SELECT * FROM daily_sales
        ), unexpected AS (
            SELECT * FROM daily_sales EXCEPT SELECT * FROM expected
        )
        SELECT (SELECT COUNT(*) FROM missing) + (SELECT COUNT(*) FROM unexpected)
             + (SELECT COUNT(*) - COUNT(DISTINCT sale_date) FROM daily_sales)
    """).fetchone()[0]
    if summary_errors:
        raise ValueError("Daily sales do not reconcile with accepted line items")
    return {"raw": raw, "accepted": accepted, "rejected": rejected}


def transform(database=DATABASE, sql_file=SQL_FILE):
    if not database.is_file():
        raise FileNotFoundError("Database missing. Run scripts/load_raw.py first.")
    with closing(sqlite3.connect(database)) as connection:
        try:
            # BEGIN is inside the SQL file. There must be no COMMIT in that file.
            # executescript runs all statements, but does not print SELECT results.
            connection.executescript(sql_file.read_text(encoding="utf-8"))
            if not connection.in_transaction:
                raise RuntimeError("Transformation must leave its transaction open")
            counts = validate(connection)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    return counts


def main():
    try:
        counts = transform()
    except Exception as error:
        raise SystemExit(f"Transformation failed: {error}") from error
    print("PASS: raw row count = accepted + rejected")
    print("PASS: every raw SourceRow appears exactly once across the two destinations")
    print("PASS: daily sales reconcile with accepted line items")
    print(f"Committed: {counts['raw']:,} raw -> {counts['accepted']:,} accepted + {counts['rejected']:,} rejected")


if __name__ == "__main__":
    main()
