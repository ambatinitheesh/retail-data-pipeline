import unittest

from test_pipeline import module


tools = module("insight_tools")


class InsightToolTests(unittest.TestCase):
    def test_accepts_aggregate_on_approved_table(self):
        query = tools.validate_analysis_sql("""
            SELECT country, COUNT(*) AS accepted_lines
            FROM staging_orders
            GROUP BY country
            ORDER BY accepted_lines DESC
        """)

        self.assertIn("public.staging_orders", query)

    def test_rejects_unsupported_queries(self):
        queries = [
            "DELETE FROM customer_predictions",
            "SELECT * FROM raw_orders",
            "SELECT * FROM pg_catalog.pg_roles",
            "SELECT * FROM daily_sales; SELECT * FROM daily_sales",
            "SELECT pg_sleep(10) FROM daily_sales",
            "SELECT * INTO copied_sales FROM daily_sales",
            "SELECT * FROM daily_sales FOR UPDATE",
        ]

        for query in queries:
            with self.subTest(query=query):
                with self.assertRaises(ValueError):
                    tools.validate_analysis_sql(query)

    def test_rejects_invalid_top_customer_limit(self):
        for limit in (0, 101, True, "20"):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    tools.get_top_customers(
                        "2011-06-17", "example_run", limit
                    )


if __name__ == "__main__":
    unittest.main()