import argparse
from datetime import date, timedelta
from pathlib import Path

import psycopg


ROOT = Path(__file__).resolve().parents[1]
SQL_PATH = ROOT / "sql/05_customer_training.sql"
DEFAULT_SNAPSHOT = date(2011, 5, 1)


def validate(cursor, snapshot_date):
    # Independently calculate expected customer features and labels.
    cursor.execute(
        """
        WITH expected AS (
            SELECT
                s.customer_id,
                COUNT(DISTINCT s.invoice_no) AS order_count,
                SUM(s.quantity::NUMERIC * s.unit_price_pence)
                    AS total_spend_pence,
                %(snapshot)s::DATE - MAX(s.sale_date)
                    AS recency_days,
                %(snapshot)s::DATE - MIN(s.sale_date)
                    AS observed_customer_age_days,
                CASE WHEN EXISTS (
                    SELECT 1
                    FROM staging_orders AS future
                    WHERE future.customer_id = s.customer_id
                      AND future.sale_date >= %(snapshot)s::DATE
                      AND future.sale_date < %(snapshot)s::DATE + 30
                ) THEN 1 ELSE 0 END AS purchased_next_30_days
            FROM staging_orders AS s
            WHERE s.customer_id IS NOT NULL
              AND s.sale_date < %(snapshot)s::DATE
            GROUP BY s.customer_id
        ),
        actual AS (
            SELECT *
            FROM customer_training
            WHERE snapshot_date = %(snapshot)s::DATE
        )
        SELECT COALESCE(e.customer_id, a.customer_id)
        FROM expected AS e
        FULL OUTER JOIN actual AS a USING (customer_id)
        WHERE e.customer_id IS NULL
           OR a.customer_id IS NULL
           OR ROW(
                a.order_count,
                a.total_spend_pence,
                a.recency_days,
                a.observed_customer_age_days,
                a.purchased_next_30_days
           ) IS DISTINCT FROM ROW(
                e.order_count,
                e.total_spend_pence,
                e.recency_days,
                e.observed_customer_age_days,
                e.purchased_next_30_days
           )
        LIMIT 5;
        """,
        {"snapshot": snapshot_date},
    )

    errors = cursor.fetchall()

    if errors:
        raise ValueError(f"Training validation failed: {errors}")

    cursor.execute(
        """
        SELECT
            COUNT(*),
            COUNT(*) FILTER (WHERE purchased_next_30_days = 1),
            COUNT(*) FILTER (WHERE purchased_next_30_days = 0)
        FROM customer_training
        WHERE snapshot_date = %s;
        """,
        (snapshot_date,),
    )

    customers, positives, negatives = cursor.fetchone()

    if customers == 0:
        raise ValueError("No eligible customers before the snapshot")

    print("PASS: customer coverage, historical features, and labels")
    return customers, positives, negatives


def main(snapshot_date=DEFAULT_SNAPSHOT):
    sql = SQL_PATH.read_text(encoding="utf-8")

    with psycopg.connect(connect_timeout=10) as connection:
        with connection.cursor() as cursor:
            # Keep staging unchanged while building and validating.
            cursor.execute("LOCK TABLE staging_orders IN SHARE MODE")

            cursor.execute("SELECT MAX(sale_date) FROM staging_orders")
            last_sale_date = cursor.fetchone()[0]

            required_last_date = snapshot_date + timedelta(days=29)

            if (
                last_sale_date is None
                or last_sale_date < required_last_date
            ):
                raise ValueError(
                    "Insufficient future coverage: "
                    f"need data through {required_last_date}, "
                    f"latest sale is {last_sale_date}"
                )

            # The SQL file reads this one-row temporary table.
            # It disappears when the transaction commits.
            cursor.execute(
                """
                CREATE TEMP TABLE training_parameters (
                    snapshot_date DATE NOT NULL
                ) ON COMMIT DROP;
                """
            )

            cursor.execute(
                "INSERT INTO training_parameters VALUES (%s)",
                (snapshot_date,),
            )

            print(f"Building training snapshot: {snapshot_date}")
            cursor.execute(sql)

            customers, positives, negatives = validate(
                cursor, snapshot_date
            )

    # Only printed after a successful commit.
    print(
        f"COMMITTED: snapshot {snapshot_date}, "
        f"{customers:,} customers, "
        f"{positives:,} positive labels, "
        f"{negatives:,} negative labels"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--snapshot-date",
        type=date.fromisoformat,
        default=DEFAULT_SNAPSHOT,
        help="Historical prediction date in YYYY-MM-DD format",
    )
    args = parser.parse_args()

    try:
        main(args.snapshot_date)
    except Exception as error:
        raise SystemExit(
            f"Customer training failed: {error}"
        ) from error