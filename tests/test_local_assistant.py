import json
import sys
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

from test_pipeline import module

insights = module("insight_tools")
with patch.dict(sys.modules, {"insight_tools": insights}):
    assistant = module("local_assistant")


def tool_message(name, arguments):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": name, "arguments": arguments}}
    ]}


def result(columns, rows):
    return {"columns": columns, "rows": rows,
            "returned_rows": len(rows), "truncated": False}


class LocalAssistantTests(unittest.TestCase):
    def test_latest_buyer_count_works_without_llm_tool_selection(self):
        runs = result(["snapshot_date", "model_run_id"], [["2011-06-17", "real_run"]])
        summary = result(
            ["snapshot_date", "model_run_id", "customers_scored", "predicted_buyers",
             "estimated_buyer_count", "minimum_threshold", "maximum_threshold"],
            [["2011-06-17", "real_run", 2856, 535, 947.12795, 0.5, 0.5]])
        fetch_summary = Mock(return_value=summary)
        with patch.dict(assistant.TOOL_FUNCTIONS, {
            "list_prediction_runs": Mock(return_value=runs),
            "get_prediction_summary": fetch_summary,
        }):
            with patch.object(assistant, "call_ollama") as model:
                answer = assistant.answer_question(
                    "How many customers are predicted to buy in the latest prediction snapshot?")
        model.assert_not_called()
        fetch_summary.assert_called_once_with(snapshot_date="2011-06-17", model_run_id="real_run")
        self.assertIn("(50%): 535", answer)

    def test_unexecuted_plan_is_not_accepted(self):
        with patch.object(assistant, "call_ollama", return_value={
            "role": "assistant", "content": "First we need to query the database."
        }) as model:
            with self.assertRaisesRegex(RuntimeError, "unverified plan"):
                assistant.answer_question("Show daily sales")
        self.assertEqual(model.call_count, 2)

    def test_snapshot_only_path_cannot_invent_predicted_buyer_count(self):
        snapshots = Mock(return_value=result(
            ["snapshot_date", "model_run_id", "customers_scored", "predicted_buyers", "estimated_buyer_count"],
            [["2011-06-17", "real_run", 2856, 535, 947.12795]]))
        responses = [tool_message("list_prediction_runs", {}),
                     {"role": "assistant", "content": "The snapshot predicts 2856 customers to buy."}]
        with patch.dict(assistant.TOOL_FUNCTIONS, {"list_prediction_runs": snapshots}):
            with patch.object(assistant, "call_ollama", side_effect=responses):
                answer = assistant.answer_question("List the prediction snapshots")
        self.assertIn("Customers scored: 2,856", answer)
        self.assertIn("stored threshold: 535", answer)
        self.assertNotIn("predicts 2856 customers to buy", answer)

    def test_summary_displays_buyers_separately_from_scored(self):
        message = {"tool_name": "get_prediction_summary", "content": json.dumps({
            "ok": True, "result": result(
                ["snapshot_date", "model_run_id", "customers_scored", "predicted_buyers",
                 "estimated_buyer_count", "minimum_threshold", "maximum_threshold"],
                [["2011-06-17", "real_run", 2856, 535, 947.12795, 0.5, 0.5]])})}
        answer = assistant.render_verified_result(message)
        self.assertIn("Customers scored: 2,856", answer)
        self.assertIn("(50%): 535", answer)
        self.assertIn("947.13 estimated buyers", answer)

    def test_sales_uses_pounds_even_if_model_labels_pence_as_pounds(self):
        sales = Mock(return_value=result(
            ["sale_date", "order_count", "line_item_count", "units_sold", "gross_sales_pence"],
            [["2011-06-01", 42, 1418, 10990, "2059569"]]))
        responses = [tool_message("get_daily_sales", {
            "start_date": "2011-06-01", "end_date": "2011-06-07"}),
            {"role": "assistant", "content": "Sales were £2059569. All dates available."}]
        with patch.dict(assistant.TOOL_FUNCTIONS, {"get_daily_sales": sales}):
            with patch.object(assistant, "call_ollama", side_effect=responses):
                answer = assistant.answer_question("Sales June 1 to June 7")
        self.assertIn("£20,595.69", answer)
        self.assertNotIn("£2059569", answer)
        self.assertNotIn("All dates available", answer)

    def test_discovers_snapshot_then_requests_top_customers(self):
        responses = iter([
            tool_message("list_prediction_runs", {}),
            tool_message("get_top_customers", {
                "snapshot_date": "2011-06-17", "model_run_id": "test_run", "limit": 5,
            }),
            {"role": "assistant", "content": "Customer 42 has probability 0.8."},
        ])
        histories = []

        def model(messages):
            histories.append(deepcopy(messages))
            return next(responses)

        snapshots = Mock(return_value=result(
            ["snapshot_date", "model_run_id"], [["2011-06-17", "test_run"]]))
        customers = Mock(return_value=result(
            ["customer_id", "purchase_probability"], [["42", 0.8]]))
        with patch.object(assistant, "call_ollama", side_effect=model):
            with patch.dict(assistant.TOOL_FUNCTIONS, {
                "list_prediction_runs": snapshots, "get_top_customers": customers,
            }):
                answer = assistant.answer_question("Show top five for latest snapshot")
        self.assertIn("0.8", answer)
        self.assertEqual(snapshots.call_count, 2)
        customers.assert_called_once_with(
            snapshot_date="2011-06-17", model_run_id="test_run", limit=5)
        self.assertEqual(histories[1][-1]["role"], "tool")
        self.assertIn("test_run", histories[1][-1]["content"])
        self.assertIn("0.8", histories[2][-1]["content"])

    def test_invented_identifiers_are_rejected_then_corrected(self):
        snapshots = Mock(return_value=result(
            ["snapshot_date", "model_run_id"], [["2011-06-17", "real_run"]]))
        customers = Mock(return_value=result(["customer_id"], [["42"]]))
        responses = [
            tool_message("get_top_customers", {
                "snapshot_date": "2023-10-15", "model_run_id": "model_123", "limit": 5}),
            tool_message("get_top_customers", {
                "snapshot_date": "2011-06-17", "model_run_id": "real_run", "limit": 5}),
            {"role": "assistant", "content": "Customer 42."},
        ]
        with patch.dict(assistant.TOOL_FUNCTIONS, {
            "list_prediction_runs": snapshots, "get_top_customers": customers,
        }):
            with patch.object(assistant, "call_ollama", side_effect=responses):
                self.assertEqual(assistant.answer_question("Top five customers"), "Customer 42.")
        customers.assert_called_once_with(
            snapshot_date="2011-06-17", model_run_id="real_run", limit=5)

    def test_latest_request_resolves_invented_ids_before_query(self):
        snapshots = Mock(return_value=result(
            ["snapshot_date", "model_run_id"],
            [["2011-06-17", "real_run"], ["2011-05-01", "older_run"]]))
        customers = Mock(return_value=result(["customer_id"], [["42"]]))
        responses = [tool_message("get_top_customers", {
            "snapshot_date": "2023-10-15", "model_run_id": "model_123", "limit": 5}),
            {"role": "assistant", "content": "Customer 42."}]
        with patch.dict(assistant.TOOL_FUNCTIONS, {
            "list_prediction_runs": snapshots, "get_top_customers": customers,
        }):
            with patch.object(assistant, "call_ollama", side_effect=responses):
                assistant.answer_question("Top five for the latest prediction snapshot")
        customers.assert_called_once_with(
            snapshot_date="2011-06-17", model_run_id="real_run", limit=5)

    def test_ambiguous_latest_does_not_query_customers(self):
        snapshots = Mock(return_value=result(
            ["snapshot_date", "model_run_id"],
            [["2011-06-17", "run_a"], ["2011-06-17", "run_b"]]))
        customers = Mock()
        with patch.dict(assistant.TOOL_FUNCTIONS, {
            "list_prediction_runs": snapshots, "get_top_customers": customers,
        }):
            response, success = assistant.execute_tool(tool_message("get_top_customers", {
                "snapshot_date": "2023-10-15", "model_run_id": "model_123", "limit": 5,
            })["tool_calls"][0], resolve_latest=True)
        self.assertFalse(success)
        self.assertIn("unique latest model", response["content"])
        customers.assert_not_called()

    def test_failed_tool_cannot_be_presented_as_no_data(self):
        responses = [tool_message("list_prediction_runs", {"limit": 5}),
                     {"role": "assistant", "content": "No data exists."}]
        with patch.object(assistant, "call_ollama", side_effect=responses):
            with self.assertRaisesRegex(RuntimeError, "not evidence that data is absent"):
                assistant.answer_question("List snapshots")

    def test_invalid_arguments_do_not_execute_tool(self):
        function = Mock()
        with patch.dict(assistant.TOOL_FUNCTIONS, {"list_prediction_runs": function}):
            response, success = assistant.execute_tool(
                tool_message("list_prediction_runs", {"limit": 5})["tool_calls"][0])
        self.assertFalse(success)
        self.assertIn("Unexpected arguments", response["content"])
        function.assert_not_called()

    def test_model_loop_stops_at_round_limit(self):
        with patch.object(assistant, "call_ollama", return_value=tool_message(
            "list_prediction_runs", {"limit": 5})) as model:
            with self.assertRaisesRegex(RuntimeError, "Model-round limit"):
                assistant.answer_question("List snapshots")
        self.assertEqual(model.call_count, assistant.MAX_ROUNDS)

    def test_validates_types_dates_and_json_arguments(self):
        call = tool_message("list_prediction_runs", "{}") ["tool_calls"][0]
        self.assertEqual(assistant.validate_tool_call(call), ("list_prediction_runs", {}))
        invalid = [
            ("get_top_customers", {"snapshot_date": "2011-06-17", "model_run_id": "x", "limit": True}),
            ("get_top_customers", {"snapshot_date": "2011-06-17", "model_run_id": "x", "limit": 21}),
            ("get_daily_sales", {"start_date": "2011-02-30", "end_date": "2011-03-01"}),
            ("get_daily_sales", {"start_date": "2011-06-01", "end_date": "2011-06-30"}),
            ("get_prediction_summary", {}),
            ("unknown_tool", {}),
        ]
        for name, arguments in invalid:
            with self.subTest(name=name, arguments=arguments):
                with self.assertRaises(ValueError):
                    assistant.validate_tool_call(tool_message(name, arguments)["tool_calls"][0])

    def test_tool_call_limit_prevents_execution(self):
        message = tool_message("list_prediction_runs", {})
        message["tool_calls"] *= assistant.MAX_TOOL_CALLS + 1
        with patch.object(assistant, "call_ollama", return_value=message):
            with patch.object(assistant, "execute_tool") as execute:
                with self.assertRaisesRegex(RuntimeError, "Tool-call limit"):
                    assistant.answer_question("List snapshots")
                execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
