from pathlib import Path

import psycopg


ROOT = Path(__file__).resolve().parents[1]
SQL_PATH = ROOT / "sql/04_customer_analytics.sql"


def validate(cursor):
    # Check that all identified customers have a summary,
    # and no unexpected customers appear.
    cursor.execute("""
        WITH expected AS (
            SELECT DISTINCT customer_id
            FROM staging_orders
            WHERE customer_id IS NOT NULL
        )
        SELECT COALESCE(e.customer_id, c.customer_id)
        FROM expected AS e
        FULL OUTER JOIN customer_analytics AS c
            ON e.customer_id = c.customer_id
        WHERE e.customer_id IS NULL
           OR c.customer_id IS NULL
        LIMIT 5;
    """)

    unexpected_customers = cursor.fetchall()

    if unexpected_customers:
        raise ValueError(
            f"Customer coverage failed: {unexpected_customers}"
        )

    print("PASS: customer IDs match identified staging customers")

    # Check purchase metrics separately for every customer.
    cursor.execute("""
        WITH expected AS (
            SELECT
                customer_id,
                COUNT(DISTINCT invoice_no) AS order_count,
                COUNT(*) AS line_item_count,
                SUM(quantity) AS units_purchased,
                SUM(quantity::NUMERIC * unit_price_pence)
                    AS total_spend_pence,
                MIN(sale_date) AS first_purchase_date,
                MAX(sale_date) AS last_purchase_date
            FROM staging_orders
            WHERE customer_id IS NOT NULL
            GROUP BY customer_id
        )
        SELECT c.customer_id
        FROM customer_analytics AS c
        JOIN expected AS e USING (customer_id)
        WHERE ROW(
            c.order_count,
            c.line_item_count,
            c.units_purchased,
            c.total_spend_pence,
            c.first_purchase_date,
            c.last_purchase_date
        ) IS DISTINCT FROM ROW(
            e.order_count,
            e.line_item_count,
            e.units_purchased,
            e.total_spend_pence,
            e.first_purchase_date,
            e.last_purchase_date
        )
        LIMIT 5;
    """)

    metric_errors = cursor.fetchall()

    if metric_errors:
        raise ValueError(
            f"Customer purchase metrics failed: {metric_errors}"
        )

    print("PASS: purchase metrics match staging for every customer")

    # Check fields calculated from the customer totals.
    cursor.execute("""
        SELECT customer_id
        FROM customer_analytics
        WHERE snapshot_date IS DISTINCT FROM (
                  SELECT MAX(sale_date) + 1
                  FROM staging_orders
              )
           OR recency_days IS DISTINCT FROM
                  snapshot_date - last_purchase_date
           OR observed_customer_age_days IS DISTINCT FROM
                  snapshot_date - first_purchase_date
           OR average_order_value_pence IS DISTINCT FROM
                  ROUND(total_spend_pence / order_count, 2)
           OR is_repeat_customer IS DISTINCT FROM
                  (order_count >= 2)
        LIMIT 5;
    """)

    derived_errors = cursor.fetchall()

    if derived_errors:
        raise ValueError(
            f"Derived customer metrics failed: {derived_errors}"
        )

    print("PASS: dates, averages, and repeat-customer flags are correct")


def main():
    sql = SQL_PATH.read_text(encoding="utf-8")

    # Psycopg reads PGHOST, PGPORT, PGUSER, PGPASSWORD,
    # and PGDATABASE from the container's environment.
    with psycopg.connect(connect_timeout=10) as connection:
        with connection.cursor() as cursor:
            print("Building customer analytics...")
            cursor.execute(sql)

            validate(cursor)

            cursor.execute("""
                SELECT
                    COUNT(*),
                    COUNT(*) FILTER (WHERE is_repeat_customer),
                    MIN(snapshot_date)
                FROM customer_analytics;
            """)

            customers, repeat_customers, snapshot_date = (
                cursor.fetchone()
            )

    # The transaction has committed before this message prints.
    print(
        f"COMMITTED: {customers:,} customers, "
        f"{repeat_customers:,} repeat customers, "
        f"snapshot date {snapshot_date}"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(
            f"Customer analytics failed: {error}"
        ) from error