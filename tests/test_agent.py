import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

from agent import TOOL_REGISTRY, run_agent
from agent.planning import (
    _create_plan, _ensure_supported_tool_steps, _filter_unrequested_tool_steps,
)
from agent.response import _format_well_data_answer
from calculator import CALCULATOR_TOOL
from weather import WEATHER_TOOL


USER = "role"


def response(content="", tool_calls=None):
    return {"message": {"content": content, "tool_calls": tool_calls or []}}


def tool_call(name, arguments):
    return response(tool_calls=[{
        "function": {"name": name, "arguments": arguments}
    }])


def sample_weather(city, temperature=24):
    return {
        "city": city,
        "country": "Pakistan",
        "temperature": temperature,
        "feelsLike": temperature,
        "humidity": 40,
        "precipitation": 0,
        "windSpeed": 8,
        "unit": "Celsius",
    }


class AgentTests(unittest.TestCase):
    def test_plural_section_mills_request_selects_well_data_search(self):
        """Recognize the plural spelling and require the structured report tool."""
        request = "how many section mills and what are the intervals between them?"
        plan = _filter_unrequested_tool_steps(request, [{
            "task": "Answer the latest user message", "tool": None, "arguments": None,
        }])
        plan = _ensure_supported_tool_steps(request, plan)

        self.assertTrue(any(step["tool"] == "search_well_data" for step in plan))

    def test_well_search_fills_missing_query_argument(self):
        """Repair a planner-selected well tool whose query is missing or blank."""
        request = "How many section mills are recorded?"
        plan = _filter_unrequested_tool_steps(request, [{
            "task": "Count section mills", "tool": "search_well_data", "arguments": {"query": " "},
        }])
        plan = _ensure_supported_tool_steps(request, plan)

        step = next(item for item in plan if item["tool"] == "search_well_data")
        self.assertEqual(step["arguments"]["query"], request)

    def test_onshore_report_number_becomes_source_document_filter(self):
        """Limit an Onshore 17 well question to the matching report filename."""
        request = "Return the section-mill intervals as JSON in Onshore 17."
        plan = _filter_unrequested_tool_steps(request, [{
            "task": "Answer the latest user message", "tool": None, "arguments": None,
        }])
        plan = _ensure_supported_tool_steps(request, plan)

        step = next(item for item in plan if item["tool"] == "search_well_data")
        self.assertEqual(step["arguments"]["source_document"], "(17)")

    def test_all_reports_scope_is_only_enabled_when_explicitly_requested(self):
        """Keep a section search on the active file unless the user asks to compare reports."""
        request = "Compare all reports and list section-mill counts."
        plan = _filter_unrequested_tool_steps(request, [{
            "task": "Answer the latest user message", "tool": None, "arguments": None,
        }])
        plan = _ensure_supported_tool_steps(request, plan)

        step = next(item for item in plan if item["tool"] == "search_well_data")
        self.assertTrue(step["arguments"]["all_documents"])

    def test_well_report_summary_triggers_knowledge_search(self):
        """Recognize a natural summary request about 'this report' as report retrieval."""
        request = "Summarize what this report records about the well. Include page references."
        plan = _filter_unrequested_tool_steps(request, [{
            "task": "Summarize report", "tool": "search_knowledge", "arguments": None,
        }])
        plan = _ensure_supported_tool_steps(request, plan)

        self.assertTrue(any(step["tool"] == "search_knowledge" for step in plan))
        step = next(step for step in plan if step["tool"] == "search_knowledge")
        self.assertEqual(step["arguments"]["query"], request)

    def test_unrecognized_report_subject_uses_semantic_text_search(self):
        """Search report prose for a requested topic outside known table sections."""
        request = "What does the attached report say about corrosion?"
        plan = _ensure_supported_tool_steps(request, [{
            "task": "Answer the latest user message", "tool": None, "arguments": None,
        }])

        selected_tools = {step["tool"] for step in plan}
        self.assertIn("search_knowledge", selected_tools)

    def test_extract_the_well_data_selects_extraction_tool(self):
        """Route the explicit extraction instruction to its own tool."""
        request = "Extract the well data"
        plan = _ensure_supported_tool_steps(request, [{
            "task": "Answer the latest user message", "tool": None, "arguments": None,
        }])

        self.assertEqual([step["tool"] for step in plan], ["extract_well_data"])

    def test_extract_well_name_is_a_report_question_not_full_export(self):
        """A request for one field should search the report, not dump all of it."""
        request = "Can you extract the well name?"
        plan = _filter_unrequested_tool_steps(request, [{
            "task": "Extract all report data", "tool": "extract_well_data", "arguments": {},
        }])
        plan = _ensure_supported_tool_steps(request, plan)

        self.assertFalse(any(step["tool"] == "extract_well_data" for step in plan))
        self.assertTrue(any(step["tool"] in {"search_well_data", "search_knowledge"} for step in plan))

    def test_extraction_request_returns_actual_json_without_final_model_rewrite(self):
        """Return tool-generated JSON directly rather than summarizing it with Ollama."""
        extracted = {
            "document_name": "well.pdf", "document_id": "abc", "sections": [], "warnings": [],
        }
        with patch("agent._execute_step", return_value={
            "status": "completed",
            "results": [{
                "document_name": "well.pdf", "document_id": "abc",
                "section_count": 0, "table_count": 0, "row_count": 0,
                "text_block_count": 0, "warnings": [],
                "found": True, "extracted_json": json.dumps(extracted),
            }],
        }) as execute:
            status, payload = run_agent(
                [{"role": "user", "content": "Extract the well data"}],
                Mock(side_effect=AssertionError("Extraction should not call Ollama")),
            )

        self.assertEqual(status, 200)
        self.assertIn('"document_name": "well.pdf"', payload["message"])
        self.assertEqual(payload["plan"][0]["tool"], "extract_well_data")
        execute.assert_called_once()

    def test_extraction_without_upload_reports_that_upload_is_needed(self):
        """Return a clear no-upload message without trying to answer from general knowledge."""
        with patch("rag.extraction.get_active_document", return_value=None):
            status, payload = run_agent(
                [{"role": "user", "content": "Extract the well data"}],
                Mock(side_effect=AssertionError("No Ollama response should be needed")),
            )

        self.assertEqual(status, 200)
        self.assertIn("Upload a PDF or DOCX", payload["message"])

    def test_plan_normalizes_integral_float_and_boolean_string_arguments(self):
        """Accept common model JSON variants without discarding the search step."""
        raw = {
            "steps": [{
                "task": "Search the report", "tool": "search_knowledge",
                "arguments": {"query": "section mill", "max_results": 5.0, "all_documents": "false"},
            }],
        }
        plan = _create_plan(
            [{"role": "user", "content": "Explain the section mill."}],
            lambda messages, **kwargs: response(json.dumps(raw)),
        )

        self.assertEqual(plan[0]["arguments"]["max_results"], 5)
        self.assertIs(plan[0]["arguments"]["all_documents"], False)

    def test_invalid_optional_document_filter_does_not_discard_search_query(self):
        """Ignore a malformed optional source filter but retain the valid query."""
        raw = {
            "steps": [{
                "task": "Find solid plugs", "tool": "search_well_data",
                "arguments": {"query": "list all solid plugs too", "source_document": None},
            }],
        }
        plan = _create_plan(
            [{"role": "user", "content": "list all solid plugs too"}],
            lambda messages, **kwargs: response(json.dumps(raw)),
        )

        self.assertEqual(plan[0]["arguments"], {"query": "list all solid plugs too"})

    def test_exact_well_data_answer_is_formatted_with_report_citation(self):
        """Format exact records locally without asking Ollama to rewrite tool JSON."""
        answer = _format_well_data_answer("How many section mills?", [{
            "tool": "search_well_data", "status": "completed", "results": [{
                "count": 2,
                "matches": [
                    {"source_document": "well.pdf"},
                    {"source_document": "well.pdf"},
                ],
            }],
        }])

        self.assertIn("2 matching entries", answer)
        self.assertIn("well.pdf", answer)

    def test_json_followup_retrieves_previous_well_question_and_returns_json(self):
        """Re-run the prior exact query and return a valid JSON answer on follow-up."""
        prior_question = "How many section mills are applied to the attached reports?"
        result = {
            "query": prior_question,
            "count": 1,
            "count_by_document": {"well.pdf": 1},
            "matches": [{
                "source_document": "well.pdf", "page_number": 2, "section": "Section Mill",
                "record_name": "Liner A", "data": {"remove_cement": "Yes"},
                "raw_values": {"REMOVE CEMENT": "Yes"},
            }],
            "found": True,
        }
        messages = [
            {"role": "user", "content": prior_question},
            {"role": "assistant", "content": "The report records one entry."},
            {"role": "user", "content": "Can you give me the JSON of it?"},
        ]
        with patch.dict(TOOL_REGISTRY, {
            "search_well_data": {"definition": TOOL_REGISTRY["search_well_data"]["definition"],
                                 "execute": Mock(return_value=result)},
        }):
            status, response_data = run_agent(messages, Mock(side_effect=AssertionError("No Ollama call expected")))

        self.assertEqual(status, 200)
        parsed = json.loads(response_data["message"])
        self.assertEqual(parsed["count"], 1)
        self.assertEqual(parsed["records_by_document"]["well.pdf"][0]["source_document"], "well.pdf")

    def test_report_number_followup_reuses_question_and_returns_one_json_object(self):
        """Treat 'in Onshore 17' as a source filter on the preceding report request."""
        prior_question = "Return the section-mill counts and intervals as JSON, grouped by source document."
        messages = [
            {"role": "user", "content": prior_question},
            {"role": "assistant", "content": "Previous response."},
            {"role": "user", "content": "in Onshore 17"},
        ]
        result = {
            "query": prior_question,
            "count": 1,
            "count_by_document": {"OnshoreSC_3C5L3T (17).pdf": 1},
            "matches": [{
                "source_document": "OnshoreSC_3C5L3T (17).pdf", "page_number": 2,
                "section": "Section Mill", "record_name": "Liner A",
                "data": {"md_top_ft": 100, "md_base_ft": 200, "remove_cement": "Yes"},
            }],
            "found": True,
        }
        execute = Mock(return_value=result)
        with patch.dict(TOOL_REGISTRY, {
            "search_well_data": {
                "definition": TOOL_REGISTRY["search_well_data"]["definition"],
                "execute": execute,
            },
        }):
            status, response_data = run_agent(
                messages, Mock(side_effect=AssertionError("Follow-up should not need an Ollama plan"))
            )

        self.assertEqual(status, 200)
        self.assertEqual(execute.call_args.kwargs["source_document"], "(17)")
        parsed = json.loads(response_data["message"])
        self.assertEqual(parsed["count"], 1)
        self.assertEqual(list(parsed["records_by_document"]), ["OnshoreSC_3C5L3T (17).pdf"])

    def run_request(self, user_text, weather_results=None, planned_steps=None):
        weather_results = weather_results or {}
        calls = []
        planned_steps = planned_steps or [
            {"task": "Respond to the user", "tool": None}
        ]

        def fake_ollama(messages, tools=None, json_schema=None, **kwargs):
            calls.append({"messages": messages, "tools": tools, "schema": json_schema})
            if json_schema and "steps" in json_schema.get("properties", {}):
                return response(json.dumps({"steps": planned_steps}))
            if json_schema:
                return response(json.dumps({"completed": True, "missing": []}))
            if messages[-1]["role"] == "user":
                try:
                    agent_payload = json.loads(messages[-1]["content"])
                except json.JSONDecodeError:
                    agent_payload = {}
                if "tool_results" in agent_payload:
                    self.assertTrue(agent_payload["tool_results"])
            return response("Completed the requested tasks.")

        weather_executor = Mock(
            side_effect=lambda city: weather_results.get(city, sample_weather(city))
        )
        with patch.dict(TOOL_REGISTRY, {
            "get_weather": {
                "definition": WEATHER_TOOL,
                "execute": weather_executor,
            },
        }):
            status, result = run_agent(
                [{USER: "user", "content": user_text}],
                fake_ollama,
            )
        return status, result, weather_executor, calls

    def test_calculates_15_percent_of_120000(self):
        status, result, _, _ = self.run_request(
            "Calculate 15% of 120,000."
        )
        self.assertEqual(status, 200)
        calculation = next(step for step in result["plan"] if step["tool"] == "calculate")
        self.assertEqual(calculation["results"][0]["result"], 18_000)
        self.assertTrue(result["self_check"]["passed"])

    def test_checks_weather_in_islamabad(self):
        status, result, weather, _ = self.run_request(
            "Check the weather in Islamabad."
        )
        self.assertEqual(status, 200)
        weather.assert_called_once_with(city="Islamabad")
        weather_step = next(step for step in result["plan"] if step["tool"] == "get_weather")
        self.assertEqual(weather_step["results"][0]["city"], "Islamabad")
        self.assertTrue(result["self_check"]["passed"])

    def test_checks_weather_in_two_cities(self):
        status, result, weather, _ = self.run_request(
            "Check the weather in Lahore and Islamabad."
        )
        self.assertEqual(status, 200)
        self.assertEqual(weather.call_count, 2)
        self.assertEqual(
            {
                step["results"][0]["city"] for step in result["plan"]
                if step["tool"] == "get_weather"
            },
            {"Lahore", "Islamabad"},
        )

    def test_checks_weather_and_calculates_in_one_request(self):
        status, result, weather, _ = self.run_request(
            "Check Islamabad's weather and calculate 15% of 120,000.",
            planned_steps=[
                {"task": "Get weather", "tool": "get_weather", "arguments": {}},
                {"task": "Calculate", "tool": "calculate", "arguments": {}},
            ],
        )
        self.assertEqual(status, 200)
        weather.assert_called_once_with(city="Islamabad")
        self.assertEqual(
            next(step for step in result["plan"] if step["tool"] == "calculate")
            ["results"][0]["result"],
            18_000,
        )
        self.assertTrue(result["self_check"]["passed"])

    def test_conditional_plan_deduplicates_both_calculation_branches(self):
        request = (
            "If Islamabad's temperature is above 30°C, calculate 20% of 100,000. "
            "Otherwise, calculate 10%."
        )
        status, result, _, _ = self.run_request(
            request,
            {"Islamabad": sample_weather("Islamabad", temperature=32)},
            planned_steps=[
                {"task": "Get weather", "tool": "get_weather", "arguments": {}},
                {
                    "task": "Calculate 20%",
                    "tool": "calculate",
                    "arguments": {"a": 100000, "b": 0.2, "operation": "multiply"},
                },
                {
                    "task": "Calculate 10%",
                    "tool": "calculate",
                    "arguments": {"a": 100000, "b": 0.1, "operation": "multiply"},
                },
            ],
        )
        self.assertEqual(status, 200)
        calculations = [step for step in result["plan"] if step["tool"] == "calculate"]
        self.assertEqual(len(calculations), 1)
        self.assertEqual(calculations[0]["results"][0]["result"], 20_000)

    def test_weather_result_selects_conditional_calculation(self):
        request = (
            "If Islamabad's temperature is above 30°C, calculate 20% of 100,000. "
            "Otherwise, calculate 10%."
        )
        status, result, weather, _ = self.run_request(
            request, {"Islamabad": sample_weather("Islamabad", temperature=32)}
        )
        self.assertEqual(status, 200)
        weather.assert_called_once_with(city="Islamabad")
        calculation = next(step for step in result["plan"] if step["tool"] == "calculate")
        self.assertEqual(calculation["results"][0]["result"], 20_000)
        self.assertEqual(calculation["condition_result"]["selected_percent"], 20)
        self.assertTrue(result["self_check"]["passed"])

    def test_otherwise_branch_uses_actual_weather_result(self):
        request = (
            "If Islamabad's temperature is above 30°C, calculate 20% of 100,000. "
            "Otherwise, calculate 10%."
        )
        status, result, _, _ = self.run_request(
            request, {"Islamabad": sample_weather("Islamabad", temperature=29)}
        )
        self.assertEqual(status, 200)
        calculation = next(step for step in result["plan"] if step["tool"] == "calculate")
        self.assertEqual(calculation["results"][0]["result"], 10_000)
        self.assertEqual(calculation["condition_result"]["selected_percent"], 10)

    def test_actual_ollama_tool_call_result_is_returned_to_model(self):
        calls = []
        weather_executor = Mock(return_value=sample_weather("Islamabad"))
        with patch.dict(TOOL_REGISTRY, {
            "get_weather": {"definition": WEATHER_TOOL, "execute": weather_executor},
        }):
            def fake_ollama(messages, tools=None, json_schema=None, **kwargs):
                calls.append({"messages": messages, "tools": tools, "schema": json_schema})
                if json_schema and "steps" in json_schema.get("properties", {}):
                    return response(json.dumps({"steps": [
                        {"task": "Get current weather", "tool": "get_weather"}
                    ]}))
                if tools:
                    if not any(item.get("role") == "tool" for item in messages):
                        return tool_call("get_weather", {"city": "Islamabad"})
                    return response("Weather received.")
                if json_schema:
                    return response(json.dumps({"completed": True, "missing": []}))
                return response("Islamabad is 24 Celsius.")

            status, result = run_agent(
                [{USER: "user", "content": "Get weather now"}],
                fake_ollama,
            )

        self.assertEqual(status, 200)
        weather_executor.assert_called_once_with(city="Islamabad")
        continuation = next(
            call for call in calls
            if call["tools"] and any(message.get("role") == "tool" for message in call["messages"])
        )
        self.assertIn("24", continuation["messages"][-1]["content"])
        self.assertEqual(result["plan"][0]["status"], "completed")

    def test_plain_text_tool_syntax_is_never_executed(self):
        weather_executor = Mock()
        with patch.dict(TOOL_REGISTRY, {
            "get_weather": {"definition": WEATHER_TOOL, "execute": weather_executor},
        }):
            def fake_ollama(messages, tools=None, json_schema=None, **kwargs):
                if json_schema and "steps" in json_schema.get("properties", {}):
                    return response(json.dumps({"steps": [
                        {"task": "Get current weather", "tool": "get_weather"}
                    ]}))
                if tools:
                    return response('(get_weather city="Islamabad")')
                if json_schema:
                    return response(json.dumps({
                        "completed": False,
                        "missing": ["weather"],
                    }))
                return response("Weather was not retrieved.")

            status, result = run_agent(
                [{USER: "user", "content": "Get current weather"}],
                fake_ollama,
            )

        self.assertEqual(status, 200)
        weather_executor.assert_not_called()
        self.assertEqual(result["plan"][0]["status"], "failed")
        self.assertFalse(result["self_check"]["passed"])

    def test_invalid_tool_arguments_are_not_executed_and_can_retry(self):
        weather_executor = Mock(return_value=sample_weather("Islamabad"))
        rounds = 0
        with patch.dict(TOOL_REGISTRY, {
            "get_weather": {"definition": WEATHER_TOOL, "execute": weather_executor},
        }):
            def fake_ollama(messages, tools=None, json_schema=None, **kwargs):
                nonlocal rounds
                if json_schema and "steps" in json_schema.get("properties", {}):
                    return response(json.dumps({"steps": [
                        {"task": "Get current weather", "tool": "get_weather"}
                    ]}))
                if tools:
                    rounds += 1
                    if rounds == 1:
                        return tool_call("get_weather", {"city": 10})
                    if rounds == 2:
                        return tool_call("get_weather", {"city": "Islamabad"})
                    return response("Weather received.")
                if json_schema:
                    return response(json.dumps({"completed": True, "missing": []}))
                return response("Islamabad is 24 Celsius.")

            status, result = run_agent(
                [{USER: "user", "content": "Get current weather now"}],
                fake_ollama,
            )

        self.assertEqual(status, 200)
        weather_executor.assert_called_once_with(city="Islamabad")
        self.assertEqual(result["plan"][0]["status"], "completed")

    def test_tool_error_is_not_marked_successful(self):
        weather_executor = Mock(side_effect=URLError("offline"))
        with patch.dict(TOOL_REGISTRY, {
            "get_weather": {"definition": WEATHER_TOOL, "execute": weather_executor},
        }):
            def fake_ollama(messages, tools=None, json_schema=None, **kwargs):
                if json_schema and "steps" in json_schema.get("properties", {}):
                    return response(json.dumps({"steps": [
                        {
                            "task": "Get weather in Atlantis",
                            "tool": "get_weather",
                            "arguments": {"city": "Atlantis"},
                        }
                    ]}))
                if json_schema:
                    return response(json.dumps({"completed": True, "missing": []}))
                return response("The weather could not be retrieved.")

            status, result = run_agent(
                [{USER: "user", "content": "Check weather in Atlantis"}],
                fake_ollama,
            )

        self.assertEqual(status, 200)
        self.assertEqual(result["plan"][0]["status"], "failed")
        self.assertFalse(result["self_check"]["passed"])
        self.assertIn("get_weather failed", result["plan"][0]["error"])


if __name__ == "__main__":
    unittest.main()
