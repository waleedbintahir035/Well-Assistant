"""Shared tool registry, response parsing, and argument validation."""
import json
import math

from tools.calculator import CALCULATOR_TOOL, calculate
from tools.weather import WEATHER_TOOL, get_weather
from tools.well_search import (
    SEARCH_KNOWLEDGE_TOOL, SEARCH_WELL_DATA_TOOL, search_knowledge, search_well_data,
)
from tools.well_extraction import EXTRACT_WELL_DATA_TOOL, extract_well_data


TOOL_REGISTRY = {
    "calculate": {"definition": CALCULATOR_TOOL, "execute": calculate},
    "get_weather": {"definition": WEATHER_TOOL, "execute": get_weather},
    "search_well_data": {"definition": SEARCH_WELL_DATA_TOOL, "execute": search_well_data},
    "search_knowledge": {"definition": SEARCH_KNOWLEDGE_TOOL, "execute": search_knowledge},
    "extract_well_data": {"definition": EXTRACT_WELL_DATA_TOOL, "execute": extract_well_data},
}

def _message_content(response):
    'Return the text body from an Ollama response.'
    message = response.get("message", {})
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise ValueError("Ollama returned an invalid message.")
    return message["content"]

def _decode_json(response, purpose):
    'Decode JSON returned by Ollama and report a clear purpose-specific error.'
    try:
        return json.loads(_message_content(response))
    except (ValueError, json.JSONDecodeError) as error:
        raise ValueError(f"Ollama returned an invalid {purpose} JSON response.") from error

def _has_planned_arguments(step):
    'Check whether a step already contains every required tool argument.'
    arguments = step.get("arguments")
    if not isinstance(arguments, dict):
        return False
    required = TOOL_REGISTRY[step["tool"]]["definition"]["function"]["parameters"].get(
        "required", []
    )
    return all(name in arguments for name in required)

def _validate_planned_arguments(tool_name, arguments):
    'Validate the known arguments supplied by the planner.'
    _validate_tool_arguments(tool_name, arguments, require_all=False)

def _normalize_planned_arguments(tool_name, arguments):
    """Coerce common JSON numeric and boolean variants before validating a plan."""
    properties = TOOL_REGISTRY[tool_name]["definition"]["function"]["parameters"]["properties"]
    normalized = dict(arguments)
    for name, value in normalized.items():
        expected = properties[name].get("type")
        if expected == "integer":
            if isinstance(value, float) and value.is_integer():
                normalized[name] = int(value)
            elif isinstance(value, str):
                try:
                    numeric = float(value.strip())
                except ValueError:
                    continue
                if math.isfinite(numeric) and numeric.is_integer():
                    normalized[name] = int(numeric)
        elif expected == "boolean":
            if isinstance(value, str) and value.strip().casefold() in {"true", "false"}:
                normalized[name] = value.strip().casefold() == "true"
            elif isinstance(value, int) and not isinstance(value, bool) and value in {0, 1}:
                normalized[name] = bool(value)
    return normalized

def _validate_tool_arguments(tool_name, arguments, require_all=True):
    'Check tool argument names, required values, types, and allowed choices.'
    if tool_name not in TOOL_REGISTRY or not isinstance(arguments, dict):
        raise ValueError(f"Arguments for {tool_name} must be an object.")
    parameters = TOOL_REGISTRY[tool_name]["definition"]["function"]["parameters"]
    properties = parameters["properties"]
    if not set(arguments).issubset(properties):
        raise ValueError(f"Unknown arguments for {tool_name}.")
    missing = set(parameters.get("required", [])) - set(arguments)
    if require_all and missing:
        raise ValueError(f"Missing required {tool_name} arguments: {', '.join(sorted(missing))}.")
    for name, value in arguments.items():
        definition = properties[name]
        expected = definition.get("type")
        valid = {
            "string": lambda item: isinstance(item, str),
            "number": lambda item: (
                isinstance(item, (int, float))
                and not isinstance(item, bool)
                and math.isfinite(item)
            ),
            "integer": lambda item: isinstance(item, int) and not isinstance(item, bool),
            "boolean": lambda item: isinstance(item, bool),
            "object": lambda item: isinstance(item, dict),
            "array": lambda item: isinstance(item, list),
        }.get(expected, lambda item: True)
        if not valid(value):
            raise ValueError(f"Invalid {expected} value for {tool_name}.{name}.")
        if "enum" in definition and value not in definition["enum"]:
            raise ValueError(f"Invalid value for {tool_name}.{name}.")
