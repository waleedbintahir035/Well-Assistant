"""Build plans and normalize supported requests before execution."""
import json
import logging
import re
from pathlib import Path

from .common import (
    TOOL_REGISTRY, _decode_json, _has_planned_arguments,
    _normalize_planned_arguments, _validate_planned_arguments,
)
from .config import (
    CONDITIONAL_PERCENT_PATTERN, CONDITIONAL_WEATHER_REFERENCE_PATTERN,
    ARITHMETIC_PATTERN, MAX_PLAN_STEPS, MATH_ACTION_PATTERN, NUMBER_TOKEN_PATTERN,
    ARITHMETIC_EXPRESSION_PATTERN, PERCENT_OF_PATTERN,
    EXPLANATORY_QUESTION_PATTERN, PLANNER_PROMPT, WEATHER_LOCATION_PATTERN,
    WEATHER_OF_LOCATION_PATTERN, WEATHER_POSSESSIVE_PATTERN,
    WEATHER_REQUEST_CUE_PATTERN, WEATHER_TERMS_PATTERN, WELL_DOCUMENT_PATTERN,
    WELL_EXTRACTION_PATTERN,
)
from rag.structured_store import get_active_document, list_documents

log = logging.getLogger("llama_chat.agent")

QUESTION_CUE_PATTERN = re.compile(
    r"^(?:what|who|whom|whose|when|where|which|how|why|is|are|was|were|"
    r"does|did|do|can|could|has|have|had|will|would|should)\b",
    re.IGNORECASE,
)


def _looks_like_question(user_request):
    """Check the request shape alone: a trailing "?", a leading question word,
    or an imperative explain/describe/summarize-style request.

    Without the explanatory check, a command like "Summarize the cementing
    operations on this well" matches neither a leading question word nor "?",
    so it fell through _wants_well_document entirely - no report search ran
    at all, and the model answered from nothing, sometimes inventing a page
    citation for information it never actually retrieved.
    """
    stripped = user_request.strip()
    return (
        stripped.endswith("?")
        or bool(QUESTION_CUE_PATTERN.match(stripped))
        or bool(EXPLANATORY_QUESTION_PATTERN.search(stripped))
    )


def _wants_well_document(user_request, source_document=None):
    """Decide whether a request should search the active report.

    Users often drop "in this report" after the first turn (e.g. a bare
    "who is the operator?"); without this fallback those follow-ups matched
    no keyword in WELL_DOCUMENT_PATTERN and silently got answered as small
    talk, with no report search at all. The fallback only applies when a
    document is actually active and the request isn't already explained by
    weather or a calculation.

    source_document: the UI's explicit per-chat report selection, when the
    caller has one (agent/__init__.py's run_agent). Treated as an
    additional "a document is in play" signal alongside the global active-
    document setting, so a bare follow-up like "who is the operator?" still
    triggers a search in a per-file chat session even if the global active-
    document setting is stale or was never set - without this, such a
    question would silently fall through to a small-talk reply instead.
    """
    if WELL_DOCUMENT_PATTERN.search(user_request):
        return True
    if (
        WEATHER_TERMS_PATTERN.search(user_request)
        or MATH_ACTION_PATTERN.search(user_request)
        or ARITHMETIC_EXPRESSION_PATTERN.search(user_request)
        or PERCENT_OF_PATTERN.search(user_request)
    ):
        return False
    return _looks_like_question(user_request) and bool(source_document or get_active_document())


def _create_plan(messages, call_ollama):
    'Ask Ollama to plan the latest request and validate the plan structure.'
    tools = [
        {
            "name": name,
            "description": tool["definition"]["function"]["description"],
            "parameters": tool["definition"]["function"]["parameters"],
        }
        for name, tool in TOOL_REGISTRY.items()
    ]
    plan_schema = {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_PLAN_STEPS,
                "items": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "tool": {
                            "anyOf": [
                                {"type": "string", "enum": list(TOOL_REGISTRY)},
                                {"type": "null"},
                            ],
                        },
                        "arguments": {
                            "anyOf": [{"type": "object"}, {"type": "null"}],
                        },
                    },
                    "required": ["task", "tool"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["steps"],
        "additionalProperties": False,
    }
    response = call_ollama(
        [{
            "role": "system",
            "content": PLANNER_PROMPT + "\nRegistered tools:\n" + json.dumps(tools),
        }, *messages],
        json_schema=plan_schema,
    )
    plan = _decode_json(response, "plan")
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_PLAN_STEPS:
        raise ValueError(f"The plan must contain between 1 and {MAX_PLAN_STEPS} steps.")

    validated = []
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("The plan contains an invalid step.")
        task, tool = step.get("task"), step.get("tool")
        if isinstance(tool, str) and tool.lower() in {"null", "none", ""}:
            tool = None
        if not isinstance(task, str) or not task.strip():
            raise ValueError("Every plan step needs a task description.")
        if tool is not None and (
            not isinstance(tool, str) or tool not in TOOL_REGISTRY
        ):
            raise ValueError(f"The plan selected an unavailable tool: {tool}.")
        arguments = step.get("arguments")
        if tool is None and arguments == {}:
            arguments = None
        if arguments is not None:
            if not isinstance(arguments, dict):
                raise ValueError("Tool arguments in the plan must be an object.")
            if tool is None:
                raise ValueError("The plan contains arguments for an unavailable tool.")
            allowed = set(
                TOOL_REGISTRY[tool]["definition"]["function"]["parameters"]["properties"]
            )
            unknown = set(arguments) - allowed
            if unknown:
                log.warning(
                    "Ignoring unsupported planner arguments for %s: %s",
                    tool, sorted(unknown),
                )
                arguments = {
                    name: value for name, value in arguments.items()
                    if name in allowed
                }
            try:
                arguments = _normalize_planned_arguments(tool, arguments)
                # A malformed optional filter should not erase valid required
                # values such as the user's search query.
                for name, value in list(arguments.items()):
                    try:
                        _validate_planned_arguments(tool, {name: value})
                    except ValueError as error:
                        log.warning(
                            "Ignoring invalid planned argument %s.%s: %s",
                            tool, name, error,
                        )
                        arguments.pop(name)
                _validate_planned_arguments(tool, arguments)
            except ValueError as error:
                log.warning(
                    "Discarding invalid planned arguments for %s: %s",
                    tool, error,
                )
                arguments = None
        validated.append({"task": task.strip(), "tool": tool, "arguments": arguments})
    return validated

def _number(value):
    'Convert a formatted number string into an integer or float.'
    value = value.replace(",", "")
    return float(value) if "." in value else int(value)

def _ensure_calculator_steps(user_request, plan):
    'Add explicit arithmetic expressions from the request to the plan.'

    operations = {
        "+": "add",
        "plus": "add",
        "-": "subtract",
        "minus": "subtract",
        "*": "multiply",
        "×": "multiply",
        "times": "multiply",
        "/": "divide",
        "÷": "divide",
    }

    claimed_steps = set()
    for match in ARITHMETIC_PATTERN.finditer(user_request):

        a = _number(match.group("a"))
        b = _number(match.group("b"))
        operation = operations[match.group("op").lower()]

        arguments = {
            "a": a,
            "b": b,
            "operation": operation
        }

        # Avoid adding a duplicate calculation.
        exact = next((
            step for step in plan
            if step["tool"] == "calculate"
            and step.get("arguments") == arguments
        ), None)
        if exact is not None:
            claimed_steps.add(id(exact))
            continue

        existing = next(
            (
                step for step in plan
                if step["tool"] == "calculate"
                and id(step) not in claimed_steps
                and not step.get("condition")
            ),
            None,
        )
        if existing is not None:
            existing["task"] = f"{operation.capitalize()} {a} and {b}"
            existing["arguments"] = arguments
            claimed_steps.add(id(existing))
            continue

        plan.append({
            "task": f"{operation.capitalize()} {a} and {b}",
            "tool": "calculate",
            "arguments": arguments
        })

    if len(plan) > MAX_PLAN_STEPS:
        raise ValueError(
            f"Request needs more than {MAX_PLAN_STEPS} plan steps."
        )

    return plan

def _detect_tool_signals(user_request):
    'Check which tool categories the latest user request plausibly needs.'
    has_weather_condition = bool(
        CONDITIONAL_PERCENT_PATTERN.search(user_request)
        or CONDITIONAL_WEATHER_REFERENCE_PATTERN.search(user_request)
    )
    wants_weather = bool(
        has_weather_condition
        or (
            WEATHER_TERMS_PATTERN.search(user_request)
            and WEATHER_REQUEST_CUE_PATTERN.search(user_request)
        )
    )
    has_percent_calculation = bool(PERCENT_OF_PATTERN.search(user_request))
    has_arithmetic = bool(ARITHMETIC_EXPRESSION_PATTERN.search(user_request))
    number_count = len(NUMBER_TOKEN_PATTERN.findall(user_request))
    wants_calculation = (
        has_percent_calculation
        or has_arithmetic
        or (number_count >= 2 and bool(MATH_ACTION_PATTERN.search(user_request)))
    )
    wants_well_document = _wants_well_document(user_request)
    wants_well_extraction = bool(WELL_EXTRACTION_PATTERN.search(user_request))
    return wants_weather, wants_calculation, wants_well_document, wants_well_extraction


def _request_needs_tool(user_request):
    'Check whether the latest user request plausibly needs any registered tool.'
    return any(_detect_tool_signals(user_request))


def _filter_unrequested_tool_steps(user_request, plan):
    """Use the latest user turn to prevent stale context from rerunning tools."""
    wants_weather, wants_calculation, wants_well_document, wants_well_extraction = (
        _detect_tool_signals(user_request)
    )

    filtered = [
        step for step in plan
        if step["tool"] is None
        or (step["tool"] == "get_weather" and wants_weather)
        or (step["tool"] == "calculate" and wants_calculation)
        or (step["tool"] == "extract_well_data" and wants_well_extraction)
        or (step["tool"] in {"search_well_data", "search_knowledge"} and wants_well_document)
    ]
    if not filtered:
        return [{
            "task": "Answer the latest user message",
            "tool": None,
            "arguments": None,
        }]
    return filtered

def _ensure_supported_tool_steps(user_request, plan, forced_source_document=None):
    """Make sure weather, arithmetic, and well-report retrieval tasks are planned.

    forced_source_document: when set (the UI has the user chatting about one
    specific selected report, not inferred from the question's own
    wording), every well-report tool call below is pinned to that file and
    never "all documents" - overriding both the filename-mention inference
    and the "2+ reports indexed -> search everything" fallback. This is the
    guarantee that a per-file chat session cannot mix in another report's
    content, no matter what the question says (even "compare all reports").
    """
    conditional = (
        CONDITIONAL_PERCENT_PATTERN.search(user_request)
        or CONDITIONAL_WEATHER_REFERENCE_PATTERN.search(user_request)
    )
    cities = _requested_weather_cities(user_request, conditional)
    conditional_city = (
        (conditional.group("city") or (cities[0] if cities else None))
        if conditional else None
    )
    if conditional and not conditional_city:
        raise ValueError("A city is required for a conditional weather calculation.")
    weather_steps = [step for step in plan if step["tool"] == "get_weather"]

    for city in cities:
        matching = next(
            (
                step for step in weather_steps
                if isinstance(step.get("arguments"), dict)
                and step["arguments"].get("city", "").casefold() == city.casefold()
            ),
            None,
        )
        if matching is None:
            reusable = next(
                (
                    step for step in weather_steps
                    if not isinstance(step.get("arguments"), dict)
                    or not step["arguments"].get("city")
                ),
                None,
            )
            matching = reusable or {
                "task": f"Get current weather for {city}",
                "tool": "get_weather",
                "arguments": {"city": city},
            }
            if matching not in plan:
                plan.append(matching)
                weather_steps.append(matching)
        else:
            matching["task"] = f"Get current weather for {city}"
        matching["task"] = f"Get current weather for {city}"
        matching["arguments"] = {"city": city}

    if not cities and WEATHER_TERMS_PATTERN.search(user_request) and not weather_steps:
        plan.append({
            "task": "Get current weather requested by the user",
            "tool": "get_weather",
            "arguments": None,
        })

    # The planner sometimes proposes more than one get_weather step for the
    # same city (e.g. a leftover "compare the cities" task it mistakenly gave
    # a weather tool call to). Keep only the first step per city so we never
    # fetch the same city's weather twice.
    seen_cities = set()
    deduped_plan = []
    for step in plan:
        if step["tool"] == "get_weather":
            city_key = (
                step["arguments"].get("city", "").casefold()
                if isinstance(step.get("arguments"), dict)
                else ""
            )
            if city_key:
                if city_key in seen_cities:
                    continue
                seen_cities.add(city_key)
        deduped_plan.append(step)
    plan[:] = deduped_plan

    match = PERCENT_OF_PATTERN.search(user_request)
    if match:
        percent, amount = (float(value.replace(",", "")) for value in match.groups())
        calculation = {
            "a": amount,
            "b": percent / 100,
            "operation": "multiply",
        }
        existing_step = next(
            (step for step in plan if step["tool"] == "calculate"),
            None,
        )
        if existing_step:
            existing_step["arguments"] = calculation
        else:
            existing_step = {
                "task": f"Calculate {match.group(1)}% of {match.group(2)}",
                "tool": "calculate",
                "arguments": calculation,
            }
            plan.append(existing_step)

    if WELL_EXTRACTION_PATTERN.search(user_request):
        plan[:] = [step for step in plan if step.get("tool") is not None]
        extraction_step = next(
            (step for step in plan if step["tool"] == "extract_well_data"), None
        )
        if extraction_step is None:
            extraction_step = {
                "task": "Extract all available data from the active uploaded well report as JSON",
                "tool": "extract_well_data",
                "arguments": {},
            }
            plan.append(extraction_step)
        else:
            extraction_step["task"] = "Extract all available data from the active uploaded well report as JSON"
            extraction_step["arguments"] = {}

    if _wants_well_document(user_request, forced_source_document) and not WELL_EXTRACTION_PATTERN.search(user_request):
        lower_request = user_request.casefold()
        if forced_source_document:
            source_document = forced_source_document
            all_documents = False
        else:
            source_document = _requested_well_document(user_request) or _match_indexed_document(user_request)
            all_documents = bool(re.search(
                r"\b(compare|all reports|all documents|every report|each report|both reports|across all reports)\b",
                lower_request,
            )) and not source_document
            if not source_document and not all_documents:
                # Nothing in the request named a specific report. With only one
                # report indexed this changes nothing; once a second report is
                # uploaded, defaulting to "just search whichever was uploaded
                # last" silently drops the other report instead of asking it too.
                try:
                    all_documents = len(list_documents()) > 1
                except Exception:
                    pass
        exact_question = bool(re.search(
            r"\b(how many|count|number of|list all|list|find|show|which|what is|what are|"
            r"depth|size|md top|md base|missing|all|recorded|greater than|less than|above|below)\b",
            lower_request,
        )) or bool(re.search(
            r"\b(casing|formation|formations|plug|plugs|perforation|section[- ]mill|pbr|fluid|punch)\b",
            lower_request,
        ))
        explanatory_question = bool(EXPLANATORY_QUESTION_PATTERN.search(lower_request))
        named_well_topic = bool(re.search(
            r"\b(well schematic|hole casing|casing|formation|plugs?|section[- ]mills?|"
            r"pbr|perforations?|solid base|cbl|vdl|casing punch|fluid base|md\s*top|md base|toc)\b",
            lower_request,
        ))
        requested_tools = []
        if exact_question or not explanatory_question:
            requested_tools.append("search_well_data")
        # Search narrative text for every report question. Table extraction can
        # miss OCR'd or unfamiliar tables, so it must not be the only search path.
        requested_tools.append("search_knowledge")
        for tool_name in requested_tools:
            existing = next((step for step in plan if step["tool"] == tool_name), None)
            if existing is not None:
                # Always use the full original question as the query, even
                # when the planner already supplied one. A small local model
                # can shorten or reword it (e.g. dropping "how many"), which
                # silently breaks count/section detection in
                # search_structured_data — that detection matches literal
                # cue words in the query text.
                arguments = existing.get("arguments")
                if not isinstance(arguments, dict):
                    arguments = {}
                arguments["query"] = user_request
                if source_document:
                    arguments["source_document"] = source_document
                arguments["all_documents"] = all_documents
                existing["arguments"] = arguments
                continue
            args = {"query": user_request}
            if source_document:
                args["source_document"] = source_document
            args["all_documents"] = all_documents
            if tool_name == "search_knowledge":
                # Smaller than Chroma's default top-k: the reranker already
                # sorts the candidate pool by actual relevance, so sending
                # fewer (but better) chunks to the final LLM call cuts prefill
                # time without losing the best matches.
                args["max_results"] = 3
            plan.append({
                "task": f"Search well reports for: {user_request[:120]}",
                "tool": tool_name,
                "arguments": args,
            })

    if conditional:
        if_percent = float(conditional.group("if_percent").replace(",", ""))
        else_percent = float(conditional.group("else_percent").replace(",", ""))
        amount = float(conditional.group("amount").replace(",", ""))
        comparison = conditional.group("comparison").casefold()
        conditional_percents = {if_percent, else_percent}
        existing_step = next((
            step for step in plan
            if step["tool"] == "calculate"
            and isinstance(step.get("arguments"), dict)
            and step["arguments"].get("a") == amount
            and step["arguments"].get("b", 0) * 100 in conditional_percents
        ), None)
        if existing_step is None:
            existing_step = next(
                (
                    step for step in plan
                    if step["tool"] == "calculate"
                    and not _has_planned_arguments(step)
                ),
                None,
            )
        if existing_step is None:
            existing_step = {
                "task": "Calculate the percentage selected by the weather condition",
                "tool": "calculate",
                "arguments": None,
            }
            plan.append(existing_step)
        plan[:] = [
            step for step in plan
            if step["tool"] != "calculate"
            or step is existing_step
            or not (
                isinstance(step.get("arguments"), dict)
                and step["arguments"].get("a") == amount
                and step["arguments"].get("b", 0) * 100 in conditional_percents
            )
        ]
        existing_step["arguments"] = None
        existing_step["condition"] = {
            "city": conditional_city,
            "comparison": comparison,
            "threshold": float(conditional.group("threshold").replace(",", "")),
            "if_percent": if_percent,
            "else_percent": else_percent,
            "amount": amount,
        }

    if conditional:
        # A conditional calculator step needs the matching weather result first.
        plan.sort(key=lambda step: 0 if step["tool"] == "get_weather" else 1 if step.get("condition") else 0)

    if len(plan) > MAX_PLAN_STEPS:
        raise ValueError(f"The plan must contain no more than {MAX_PLAN_STEPS} steps.")
    return plan


def _requested_well_document(user_request):
    """Extract an Onshore report suffix such as 'Onshore 17' as a filename filter."""
    if not re.search(r"\bonshore\b", user_request, re.IGNORECASE):
        return None
    match = re.search(r"\((\d+)\)", user_request)
    if not match:
        match = re.search(r"\bonshore(?:\s*sc)?[\s_-]+(\d+)\b", user_request, re.IGNORECASE)
    return f"({match.group(1)})" if match else None


_FILENAME_STOPWORDS = {
    "report", "reports", "document", "documents", "well", "wells", "data",
    "file", "files", "energy", "pdf", "docx", "doc", "final", "copy", "new",
}


def _match_indexed_document(user_request):
    """Match a report named in the request against actual indexed filenames.

    _requested_well_document only recognizes the legacy "Onshore N" naming
    convention. Once more than one report is indexed, a plain mention like
    "answers from xyz report" needs to route to xyz's file specifically
    instead of always falling back to whichever report was uploaded last.
    Only returns a filename when exactly one indexed document's distinctive
    name tokens appear in the request, so an ambiguous mention is left alone
    rather than guessing.
    """
    try:
        documents = list_documents()
    except Exception:
        return None
    request_tokens = set(re.findall(r"[a-z0-9]+", user_request.casefold()))
    if not request_tokens:
        return None
    matches = []
    for item in documents:
        stem = Path(item["source_name"]).stem
        # Split camelCase boundaries first (e.g. "mergedSampleData" ->
        # "merged Sample Data") so a plain-language mention of one word can
        # still match, not just the filename's single run-together form.
        spaced_stem = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stem)
        tokens = {
            token for token in re.findall(r"[a-z0-9]+", spaced_stem.casefold())
            if token not in _FILENAME_STOPWORDS and len(token) > 2
        }
        if tokens and tokens & request_tokens:
            matches.append(item["source_name"])
    return matches[0] if len(matches) == 1 else None


def _requested_weather_cities(user_request, conditional=None):
    'Find distinct city names explicitly mentioned for weather requests.'
    # "at TD" or "in Zone A" only name a place when the question is actually about the weather.
    if not conditional and not WEATHER_TERMS_PATTERN.search(user_request):
        return []
    candidates = []
    if conditional and conditional.group("city"):
        candidates.append(conditional.group("city"))
    candidates.extend(match.group(1) for match in WEATHER_LOCATION_PATTERN.finditer(user_request))
    candidates.extend(match.group(1) for match in WEATHER_OF_LOCATION_PATTERN.finditer(user_request))
    candidates.extend(match.group(1) for match in WEATHER_POSSESSIVE_PATTERN.finditer(user_request))

    cities = []
    for candidate in candidates:
        for part in re.split(r"\s*,\s*|\s+and\s+|\s*&\s*", candidate):
            city = part.strip()
            if city and city.casefold() not in {item.casefold() for item in cities}:
                cities.append(city)
    return cities
