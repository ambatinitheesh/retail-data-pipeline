import os
from pathlib import Path

import psycopg


ROOT = Path(__file__).resolve().parents[1]
SQL_PATH = ROOT / "sql/03_transform_postgres.sql"


def validate(cursor):
    # Check 1: input and output counts must balance.
    cursor.execute("""
        SELECT
            (SELECT COUNT(*) FROM raw_orders),
            (SELECT COUNT(*) FROM staging_orders),
            (SELECT COUNT(*) FROM rejected_orders);
    """)

    raw, accepted, rejected = cursor.fetchone()

    if raw != accepted + rejected:
        raise ValueError(
            f"Counts do not balance: {raw} raw, "
            f"{accepted} accepted, {rejected} rejected"
        )

    print("PASS: row counts balance")

    # Check 2: every raw ID must appear in exactly one destination.
    cursor.execute("""
        WITH destinations AS (
            SELECT source_row FROM staging_orders
            UNION ALL
            SELECT source_row FROM rejected_orders
        )
        SELECT
            COALESCE(r.source_row, d.source_row),
            COUNT(d.source_row)
        FROM raw_orders AS r
        FULL OUTER JOIN destinations AS d
            ON r.source_row = d.source_row
        GROUP BY r.source_row, d.source_row
        HAVING r.source_row IS NULL
            OR COUNT(d.source_row) <> 1
        LIMIT 5;
    """)

    routing_problems = cursor.fetchall()

    if routing_problems:
        raise ValueError(
            f"Source-row routing failed. Examples: {routing_problems}"
        )

    print("PASS: each raw row appears in exactly one destination")

    # Check 3: compare all daily metrics for every date.
    cursor.execute("""
        WITH expected AS (
            SELECT
                sale_date,
                COUNT(DISTINCT invoice_no) AS order_count,
                COUNT(*) AS line_item_count,
                SUM(quantity) AS units_sold,
                SUM(quantity::NUMERIC * unit_price_pence)
                    AS gross_sales_pence
            FROM staging_orders
            GROUP BY sale_date
        ),
        missing_or_different AS (
            SELECT * FROM expected
            EXCEPT
            SELECT
                sale_date, order_count, line_item_count,
                units_sold, gross_sales_pence
            FROM daily_sales
        ),
        unexpected_or_different AS (
            SELECT
                sale_date, order_count, line_item_count,
                units_sold, gross_sales_pence
            FROM daily_sales
            EXCEPT
            SELECT * FROM expected
        )
        SELECT
            (SELECT COUNT(*) FROM missing_or_different)
            +
            (SELECT COUNT(*) FROM unexpected_or_different);
    """)

    differences = cursor.fetchone()[0]

    if differences != 0:
        raise ValueError(
            f"Daily sales validation failed: {differences} differences"
        )

    print("PASS: every daily summary matches staging records")

    cursor.execute("SELECT COUNT(*) FROM daily_sales;")
    days = cursor.fetchone()[0]

    return raw, accepted, rejected, days


def main():
    sql = SQL_PATH.read_text(encoding="utf-8")

    with psycopg.connect(
        host=os.environ["PGHOST"],
        port=int(os.environ["PGPORT"]),
        dbname=os.environ["PGDATABASE"],
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        connect_timeout=10,
    ) as connection:

        with connection.cursor() as cursor:
            # Keep the raw input stable throughout this transaction.
            cursor.execute("LOCK TABLE raw_orders IN SHARE MODE;")

            print("Running PostgreSQL transformations...")
            cursor.execute(sql)

            print("Checking the results...")
            raw, accepted, rejected, days = validate(cursor)

    # The connection context committed successfully before reaching here.
    print(
        f"COMMITTED: {raw:,} raw -> "
        f"{accepted:,} accepted + {rejected:,} rejected; "
        f"{days} daily summaries"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"Transformation failed: {error}") from error