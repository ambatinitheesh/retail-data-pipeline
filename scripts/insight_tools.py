import argparse
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import sqlglot
from sqlglot import exp


TABLES = {
    "customer_predictions",
    "customer_analytics",
    "daily_sales",
    "staging_orders",
}

MAX_ROWS = 100

# Intentionally small SQL vocabulary for the first version.
# Unsupported expressions are rejected before database execution.
ALLOWED_NODES = {
    "select", "column", "identifier", "table", "from",
    "where", "group", "having", "order", "ordered",
    "limit", "offset", "literal", "star", "alias",
    "tablealias", "join", "distinct",
    "and", "or", "not", "eq", "neq", "gt", "gte", "lt", "lte",
    "is", "null", "boolean", "in", "between", "paren",
    "add", "sub", "mul", "div", "mod", "neg",
    "count", "sum", "avg", "min", "max", "round",
    "coalesce", "nullif", "filter", "case", "if",
}

NOTES = [
    "Money columns ending in _pence contain pence, not pounds.",
    "Predictions are estimates, not observed future purchases.",
    "Filter predictions by both snapshot_date and model_run_id.",
    "customer_analytics contains the latest analytics snapshot only.",
    "staging_orders contains accepted lines from a sampled dataset.",
    "COUNT(*) on staging_orders counts lines, not distinct orders.",
]


def json_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        # Preserve exact monetary values.
        return str(value)
    if isinstance(value, str) and len(value) > 500:
        return value[:500] + "... [truncated]"
    return value


def _read(query, parameters=()):
    # Never call this private helper directly from an LLM request.
    with psycopg.connect(connect_timeout=10) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '5s'")
            cursor.execute("SET LOCAL lock_timeout = '2s'")
            cursor.execute(
                "SET LOCAL search_path = pg_catalog, public"
            )

            cursor.execute("""
                SELECT
                    current_user,
                    rolsuper,
                    rolcreaterole,
                    rolcreatedb
                FROM pg_roles
                WHERE rolname = current_user;
            """)

            user, superuser, create_role, create_db = cursor.fetchone()

            if (
                user != "retail_assistant"
                or superuser
                or create_role
                or create_db
            ):
                raise ValueError(
                    "Tools must use the restricted retail_assistant account"
                )

            # The extra row tells us whether results were truncated.
            bounded_query = (
                f"SELECT * FROM ({query}) AS tool_result "
                f"LIMIT {MAX_ROWS + 1}"
            )

            cursor.execute(bounded_query, parameters or None)
            columns = [column.name for column in cursor.description]
            rows = cursor.fetchall()

    result = {
        "columns": columns,
        "rows": [
            [json_value(value) for value in row]
            for row in rows[:MAX_ROWS]
        ],
        "returned_rows": min(len(rows), MAX_ROWS),
        "truncated": len(rows) > MAX_ROWS,
        "sql": query,
        "parameters": [json_value(value) for value in parameters],
    }

    if len(json.dumps(result)) > 40000:
        raise ValueError(
            "Result is too large; select fewer columns or aggregate it"
        )

    return result


def validate_analysis_sql(query):
    if not isinstance(query, str) or not query.strip():
        raise ValueError("SQL must be a nonempty string")

    if len(query) > 10000:
        raise ValueError("SQL is too long")

    try:
        statements = sqlglot.parse(query, read="postgres")
    except sqlglot.errors.ParseError as error:
        raise ValueError("SQL could not be parsed") from error

    if len(statements) != 1 or not isinstance(
        statements[0], exp.Select
    ):
        raise ValueError("Provide exactly one SELECT query")

    tree = statements[0]

    # Validate all expressions, including anything nested.
    for node in tree.walk():
        if node.key not in ALLOWED_NODES:
            raise ValueError(
                f"Unsupported SQL expression: {node.key}"
            )

    tables = list(tree.find_all(exp.Table))

    if not tables:
        raise ValueError("Query must read an approved table")

    for table in tables:
        if (
            table.name not in TABLES
            or table.db not in ("", "public")
            or table.catalog
        ):
            raise ValueError(
                f"Table is not available: {table.sql()}"
            )

        # Remove ambiguity about which schema is being queried.
        table.set("db", exp.to_identifier("public"))

    # Execute SQL reconstructed from the inspected expression tree.
    return tree.sql(dialect="postgres")


def run_analysis_sql(query):
    return _read(validate_analysis_sql(query))


def get_schema():
    result = _read(
        """
        SELECT
            table_name,
            column_name,
            data_type,
            is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = ANY(%s)
        ORDER BY table_name, ordinal_position
        """,
        (sorted(TABLES),),
    )
    result["notes"] = NOTES
    return result


def list_prediction_runs():
    return _read("""
        SELECT
            snapshot_date,
            model_run_id,
            COUNT(*) AS customers_scored,
            COUNT(*) FILTER (WHERE predicted_purchase) AS predicted_buyers,
            SUM(purchase_probability) AS estimated_buyer_count,
            MIN(threshold) AS minimum_threshold,
            MAX(threshold) AS maximum_threshold,
            MAX(scored_at) AS last_scored_at
        FROM public.customer_predictions
        GROUP BY snapshot_date, model_run_id
        ORDER BY snapshot_date DESC, model_run_id
    """)


def _prediction_parameters(snapshot_date, model_run_id):
    parsed_date = date.fromisoformat(snapshot_date)

    if (
        not isinstance(model_run_id, str)
        or not model_run_id
        or len(model_run_id) > 100
    ):
        raise ValueError("Invalid model run ID")

    return parsed_date, model_run_id


def get_prediction_summary(snapshot_date, model_run_id):
    parameters = _prediction_parameters(
        snapshot_date, model_run_id
    )

    result = _read(
        """
        SELECT
            snapshot_date,
            model_run_id,
            COUNT(*) AS customers_scored,
            COUNT(*) FILTER (
                WHERE predicted_purchase
            ) AS predicted_buyers,
            AVG(purchase_probability) AS average_probability,
            SUM(purchase_probability) AS estimated_buyer_count,
            MIN(threshold) AS minimum_threshold,
            MAX(threshold) AS maximum_threshold
        FROM public.customer_predictions
        WHERE snapshot_date = %s
          AND model_run_id = %s
        GROUP BY snapshot_date, model_run_id
        """,
        parameters,
    )

    if not result["rows"]:
        raise ValueError("No predictions for that date and model")

    return result


def get_top_customers(snapshot_date, model_run_id, limit=20):
    if type(limit) is not int or not 1 <= limit <= MAX_ROWS:
        raise ValueError("limit must be an integer from 1 to 100")

    parameters = _prediction_parameters(
        snapshot_date, model_run_id
    )

    return _read(
        """
        SELECT
            customer_id,
            snapshot_date,
            model_run_id,
            purchase_probability,
            threshold,
            predicted_purchase
        FROM public.customer_predictions
        WHERE snapshot_date = %s
          AND model_run_id = %s
        ORDER BY purchase_probability DESC, customer_id
        LIMIT %s
        """,
        (*parameters, limit),
    )


def get_daily_sales(start_date, end_date):
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)

    if start > end:
        raise ValueError("start_date must not be after end_date")

    return _read(
        """
        SELECT
            sale_date,
            order_count,
            line_item_count,
            units_sold,
            gross_sales_pence
        FROM public.daily_sales
        WHERE sale_date BETWEEN %s AND %s
        ORDER BY sale_date
        """,
        (start, end),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "tool",
        choices=[
            "schema", "snapshots", "summary",
            "top", "sales", "sql",
        ],
    )
    parser.add_argument("--snapshot-date")
    parser.add_argument("--model-run-id")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--start-date")
    parser.add_argument("--end-date")
    parser.add_argument("--sql-file")
    args = parser.parse_args()

    if args.tool == "schema":
        result = get_schema()
    elif args.tool == "snapshots":
        result = list_prediction_runs()
    elif args.tool == "summary":
        result = get_prediction_summary(
            args.snapshot_date, args.model_run_id
        )
    elif args.tool == "top":
        result = get_top_customers(
            args.snapshot_date, args.model_run_id, args.limit
        )
    elif args.tool == "sales":
        result = get_daily_sales(
            args.start_date, args.end_date
        )
    else:
        if not args.sql_file:
            raise ValueError("--sql-file is required")
        result = run_analysis_sql(
            Path(args.sql_file).read_text(encoding="utf-8")
        )

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(f"Insight tool failed: {error}") from error
