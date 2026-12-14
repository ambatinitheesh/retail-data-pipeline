import json
import sys
import unittest
from unittest.mock import Mock, patch

from test_pipeline import module

insights = module("insight_tools")
with patch.dict(sys.modules, {"insight_tools": insights}):
    reviewed = module("reviewed_sql")

SCHEMA = {
    "columns": ["table_name", "column_name", "data_type", "is_nullable"],
    "rows": [["staging_orders", name, kind, "YES"] for name, kind in (
        ("country", "text"), ("quantity", "integer"),
        ("unit_price_pence", "bigint"), ("invoice_no", "text"),
    )],
    "truncated": False,
    "notes": ["Money is stored in pence."],
}
QUERY = "SELECT country, SUM(quantity * 1.0 * unit_price_pence) / 100.0 AS sales_gbp FROM staging_orders GROUP BY country ORDER BY sales_gbp DESC LIMIT 10"


def proposal(query=QUERY, reason="Sales by country in pounds."):
    return {"role": "assistant", "content": json.dumps({"sql": query, "reason": reason})}


class ReviewedSQLTests(unittest.TestCase):
    def setUp(self):
        self.schema_patch = patch.object(reviewed, "get_schema", return_value=SCHEMA)
        self.schema_patch.start()
        self.addCleanup(self.schema_patch.stop)

    def test_approval_precedes_exact_query_execution(self):
        events = []

        def approve(query):
            events.append(("approve", query))
            return True

        def execute(query):
            events.append(("execute", query))
            return {"columns": ["country", "sales_gbp"], "rows": [["UK", "20595.69"]],
                    "returned_rows": 1, "truncated": False}

        with patch.object(reviewed, "run_analysis_sql", side_effect=execute):
            outcome = reviewed.reviewed_analysis("Sales by country", Mock(return_value=proposal()), approve)
        self.assertEqual(outcome["status"], "executed")
        self.assertEqual(events, [("approve", outcome["sql"]), ("execute", outcome["sql"])])
        self.assertIn("public.staging_orders", outcome["sql"])
        self.assertIn("20595.69", reviewed.format_analysis(outcome))

    def test_decline_or_preview_never_executes(self):
        for preview in (False, True):
            with self.subTest(preview=preview):
                approve = Mock(return_value=False)
                with patch.object(reviewed, "run_analysis_sql") as execute:
                    outcome = reviewed.reviewed_analysis(
                        "Sales", Mock(return_value=proposal()), approve, preview_only=preview)
                execute.assert_not_called()
                self.assertEqual(outcome["status"], "preview" if preview else "declined")
                if preview:
                    approve.assert_not_called()

    def test_write_unknown_table_and_unknown_column_rejected_before_approval(self):
        for query in ("DELETE FROM staging_orders", "SELECT email FROM staging_orders",
                      "SELECT country FROM raw_orders", "SELECT pg_sleep(10) FROM staging_orders",
                      "SELECT s.country FROM staging_orders s",
                      "SELECT country FROM staging_orders CROSS JOIN staging_orders"):
            with self.subTest(query=query):
                approve = Mock(return_value=True)
                with patch.object(reviewed, "run_analysis_sql") as execute:
                    with self.assertRaises(ValueError):
                        reviewed.reviewed_analysis("Question", Mock(return_value=proposal(query)), approve)
                approve.assert_not_called()
                execute.assert_not_called()

    def test_correction_only_approves_corrected_query(self):
        approve = Mock(return_value=False)
        model = Mock(side_effect=[proposal("SELECT email FROM staging_orders"), proposal()])
        reviewed.reviewed_analysis("Sales", model, approve)
        self.assertEqual(model.call_count, 2)
        self.assertNotIn("email", approve.call_args.args[0])

    def test_missing_data_does_not_execute(self):
        approve = Mock()
        with patch.object(reviewed, "run_analysis_sql") as execute:
            outcome = reviewed.reviewed_analysis(
                "What are customers' email addresses?",
                Mock(return_value=proposal(None, "Email addresses are unavailable.")), approve)
        self.assertEqual(outcome["status"], "needs_clarification")
        approve.assert_not_called()
        execute.assert_not_called()

    def test_empty_rows_are_not_invented(self):
        outcome = {"status": "executed", "result": {"rows": []}}
        self.assertIn("no matching rows", reviewed.format_analysis(outcome))

    def test_eof_and_default_response_decline(self):
        for answer in ("", "y", "no"):
            with patch("builtins.input", return_value=answer):
                self.assertFalse(reviewed.confirm_sql(QUERY))
        with patch("builtins.input", side_effect=EOFError):
            self.assertFalse(reviewed.confirm_sql(QUERY))

    def test_truncated_schema_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "truncated"):
            reviewed.schema_context({**SCHEMA, "truncated": True})

    def test_table_focus_limits_model_context(self):
        model = Mock(return_value=proposal())
        reviewed.propose_sql("Sales by country", model, table_name="staging_orders")
        context = json.loads(model.call_args.args[0][1]["content"])
        self.assertEqual(set(context["available_tables"]), {"staging_orders"})
        with self.assertRaisesRegex(ValueError, "approved schema"):
            reviewed.propose_sql("Sales", model, table_name="raw_orders")

    def test_gbp_alias_requires_pence_conversion_before_approval(self):
        bad = QUERY.replace(" / 100.0", "")
        approve = Mock(return_value=False)
        model = Mock(side_effect=[proposal(bad), proposal(QUERY)])
        reviewed.reviewed_analysis("Sales in pounds", model, approve)
        self.assertEqual(model.call_count, 2)
        self.assertIn(" / 100.0", approve.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
