"""Execute planned tool steps and check the results they return."""
import json
import logging
import math
from urllib.error import HTTPError, URLError

from .common import (
    TOOL_REGISTRY, _has_planned_arguments, _validate_tool_arguments,
)
from .config import MAX_STEP_ATTEMPTS, MAX_TOOL_CALLS_PER_STEP, TOOL_STEP_PROMPT

log = logging.getLogger("llama_chat.agent")


def _resolve_condition(step, prior_results):
    'Select conditional calculation arguments from the earlier weather result.'
    condition = step.get("condition")
    if not condition:
        return step.get("arguments")
    weather = next(
        (
            weather_result
            for record in prior_results
            if record["tool"] == "get_weather"
            and record["status"] == "completed"
            for weather_result in record["results"]
            if weather_result["city"].casefold() == condition["city"].casefold()
        ),
        None,
    )
    if weather is None:
        raise ValueError(f"No successful weather result is available for {condition['city']}.")
    temperature = weather["temperature"]
    threshold = condition["threshold"]
    comparison = condition["comparison"]
    test = {
        "above": lambda: temperature > threshold,
        "over": lambda: temperature > threshold,
        "greater than": lambda: temperature > threshold,
        "higher than": lambda: temperature > threshold,
        "at least": lambda: temperature >= threshold,
        ">": lambda: temperature > threshold,
        ">=": lambda: temperature >= threshold,
        "below": lambda: temperature < threshold,
        "under": lambda: temperature < threshold,
        "less than": lambda: temperature < threshold,
        "lower than": lambda: temperature < threshold,
        "at most": lambda: temperature <= threshold,
        "<": lambda: temperature < threshold,
        "<=": lambda: temperature <= threshold,
    }.get(comparison)
    if test is None:
        raise ValueError(f"Unsupported temperature comparison: {comparison}.")
    matched = test()
    percent = condition["if_percent"] if matched else condition["else_percent"]
    step["condition_result"] = {
        "city": condition["city"],
        "temperature": temperature,
        "threshold": threshold,
        "comparison": comparison,
        "selected_percent": percent,
        "condition_met": matched,
    }
    return {
        "a": condition["amount"],
        "b": percent / 100,
        "operation": "multiply",
    }

def _execute_step(step, messages, prior_results, call_ollama):
    'Run one planned tool step, validating calls and retrying failures within limits.'
    # 1. Find the registered tool and resolve any arguments that depend on
    # earlier results, such as choosing a percentage from the weather.
    tool_name = step["tool"]
    tool = TOOL_REGISTRY[tool_name]
    available_tool = [tool["definition"]]
    planned_arguments = _resolve_condition(step, prior_results)
    step["arguments"] = planned_arguments

    # 2. If the planner already supplied complete arguments, run the tool
    # directly; there is no need to ask Ollama to produce another tool call.
    if _has_planned_arguments(step):
        result = _run_tool(tool_name, planned_arguments)
        if _tool_result_is_valid(tool_name, result, planned_arguments):
            return {"status": "completed", "results": [result]}
        return {
            "status": "failed",
            "results": [result],
            "error": result.get("error", "The tool returned invalid data."),
        }

    # 3. Otherwise, ask Ollama to make this one specific tool call, giving it
    # the conversation and results from earlier steps for context.
    step_messages = [
        {"role": "system", "content": TOOL_STEP_PROMPT},
        *messages,
        {
            "role": "user",
            "content": json.dumps({
                "current_step": step["task"],
                "prior_tool_results": prior_results,
            }),
        },
    ]
    results = []
    failed_attempts = 0
    latest_batch_succeeded = False
    # 4. Retry this step when Ollama returns no call or invalid arguments,
    # within the per-step limits. Successful results are fed back on retry.
    for _ in range(MAX_TOOL_CALLS_PER_STEP + MAX_STEP_ATTEMPTS):
        response = call_ollama(step_messages, tools=available_tool)
        message = response.get("message", {})

        # 5. Reject malformed responses and responses that ask for no tool.
        if not isinstance(message, dict):
            return {"status": "failed", "error": "Ollama returned an invalid tool response."}
        calls = message.get("tool_calls", [])
        if not isinstance(calls, list):
            return {"status": "failed", "error": "Ollama returned invalid tool calls."}
        if not calls:
            if latest_batch_succeeded:
                return {"status": "completed", "results": results}
            log.warning(
                "tool=%s status=no_tool_call content=%r",
                tool_name,
                message.get("content", ""),
            )
            step_messages.extend((
                message,
                {"role": "user", "content": (
                    f"Do not describe or print a tool call. Use the actual {tool_name} "
                    "tool now; plain text is not an execution."
                )},
            ))
            continue
        if len(calls) > MAX_TOOL_CALLS_PER_STEP:
            return {"status": "failed", "error": "The model requested too many tool calls."}

        # 6. Check every requested call: it must name this tool and use only
        # valid arguments before any code is executed.
        step_messages.append(message)
        batch_succeeded = True
        for call in calls:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            if not isinstance(function, dict):
                return {"status": "failed", "error": "The model returned an invalid tool call."}
            if function.get("name") != tool_name:
                return {"status": "failed", "error": "The model requested an unplanned tool."}
            arguments = function.get("arguments", {})
            if isinstance(arguments, dict):
                allowed = set(
                    tool["definition"]["function"]["parameters"]["properties"]
                )
                unknown = set(arguments) - allowed
                if unknown:
                    log.warning(
                        "Ignoring unsupported tool-call arguments for %s: %s",
                        tool_name, sorted(unknown),
                    )
                    arguments = {
                        name: value for name, value in arguments.items()
                        if name in allowed
                    }
            try:
                _validate_tool_arguments(tool_name, arguments)
            except ValueError as error:
                log.warning(
                    "tool=%s arguments=%s status=invalid error=%s",
                    tool_name, json.dumps(arguments), error,
                )
                result = {"error": str(error)}
                step_messages.append({
                    "role": "tool",
                    "tool_name": tool_name,
                    "content": json.dumps(result),
                })
                results.append(result)
                batch_succeeded = False
                failed_attempts += 1
                if failed_attempts >= MAX_STEP_ATTEMPTS:
                    return {"status": "failed", "results": results, "error": str(error)}
                continue
            # 7. Execute the validated call, return its result to Ollama, and
            # retry if the tool reports an error or returns invalid data.
            result = _run_tool(tool_name, arguments)
            results.append(result)
            step_messages.append({
                "role": "tool",
                "tool_name": tool_name,
                "content": json.dumps(result),
            })
            if not _tool_result_is_valid(tool_name, result, arguments):
                batch_succeeded = False
                failed_attempts += 1
                if failed_attempts >= MAX_STEP_ATTEMPTS:
                    return {
                        "status": "failed",
                        "results": results,
                        "error": result.get("error", "The tool returned invalid data."),
                    }
        latest_batch_succeeded = batch_succeeded

    return {
        "status": "completed" if latest_batch_succeeded else "failed",
        "results": results,
        **({} if latest_batch_succeeded else {
            "error": "The tool step was not completed within its call limit."
        }),
    }

def _run_tool(tool_name, arguments):
    'Execute a registered tool and convert expected failures into structured results.'
    try:
        _validate_tool_arguments(tool_name, arguments)
    except ValueError as error:
        result = {"error": str(error)}
        log.error(
            "tool=%s arguments=%s status=invalid result=%s",
            tool_name, json.dumps(arguments), json.dumps(result),
        )
        return result

    try:
        result = TOOL_REGISTRY[tool_name]["execute"](**arguments)
        if isinstance(result, dict) and result.get("error"):
            log.error(
                "tool=%s arguments=%s status=failure result=%s",
                tool_name, json.dumps(arguments), json.dumps(result, ensure_ascii=False),
            )
            return result
        if not _tool_result_is_valid(tool_name, result, arguments):
            raise ValueError("The tool returned invalid data.")
        if tool_name == "get_weather" and arguments.get("city", "").casefold() != result[
            "city"
        ].casefold():
            raise ValueError("The weather service returned data for a different city.")
        log.info(
            "tool=%s arguments=%s status=success result=%s",
            tool_name, json.dumps(arguments), json.dumps(
                {
                    key: value for key, value in result.items()
                    if key not in {"extracted_json", "download_content", "saved_artifact"}
                } if tool_name == "extract_well_data" else result,
                ensure_ascii=False,
            ),
        )
        return result
    except (
        HTTPError, URLError, TimeoutError, json.JSONDecodeError,
        UnicodeDecodeError, KeyError, ValueError, TypeError, OverflowError,
    ) as error:
        result = {"error": f"{tool_name} failed: {error}"}
        log.exception(
            "tool=%s arguments=%s status=failure result=%s",
            tool_name, json.dumps(arguments), json.dumps(result),
        )
        return result

def _tool_result_is_valid(tool_name, result, arguments=None):
    'Check that a tool result contains the expected valid data.'
    if not isinstance(result, dict) or result.get("error"):
        return False
    if tool_name == "get_weather":
        temperature = result.get("temperature")
        return (
            isinstance(result.get("city"), str)
            and bool(result["city"].strip())
            and isinstance(temperature, (int, float))
            and not isinstance(temperature, bool)
            and math.isfinite(temperature)
        )
    if tool_name == "calculate":
        value = result.get("result")
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and result.get("operation") in {"add", "subtract", "multiply", "divide"}
        )
    if tool_name in {"search_well_data", "search_knowledge"}:
        return isinstance(result.get("matches"), list) and isinstance(result.get("found"), bool)
    if tool_name == "extract_well_data":
        return (
            isinstance(result.get("document_name"), str)
            and bool(result["document_name"])
            and isinstance(result.get("section_count"), int)
            and isinstance(result.get("table_count"), int)
            and isinstance(result.get("row_count"), int)
            and isinstance(result.get("text_block_count"), int)
            and (isinstance(result.get("extracted_json"), str)
                 or isinstance(result.get("download_content"), str))
        )
    return False
