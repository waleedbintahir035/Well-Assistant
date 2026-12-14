"""Google Gemini client with the same call shape as the Ollama helpers.

The agent was written against Ollama's chat format (messages in, a dict with
"message": {"content", "tool_calls"} out). This module translates to and from
the Gemini REST API so the agent code does not change. Uses only the standard
library. The API key is read from the environment and is never logged.
"""

import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import envfile

envfile.load()

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.1-flash-lite"
DEFAULT_FALLBACKS = "gemini-3.1-flash-lite-preview,gemini-3.5-flash-lite"
# Normal replies start within 1-6s. A longer silence means Google is stalling, so
# give up quickly and let the next model (or Ollama) take over.
# A stalled request is abandoned (and the next model tried) after this long.
# Streaming answers start arriving within a second or two, so they get less time.
REQUEST_TIMEOUT = 20
STREAM_TIMEOUT = 10


class GeminiError(RuntimeError):
    """Any failure talking to Gemini (network, quota, blocked content...)."""


def api_key():
    return os.environ.get("GEMINI_API_KEY", "").strip()


def model_name():
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL


def model_chain():
    """Primary model first, then backups to try when it is overloaded or retired."""
    extra = os.environ.get("GEMINI_FALLBACK_MODELS", DEFAULT_FALLBACKS)
    chain = [model_name()] + [m.strip() for m in extra.split(",") if m.strip()]
    return list(dict.fromkeys(chain))


# A model that just failed (overloaded / unavailable) is skipped briefly so
# every question doesn't first wait on a model known to be down.
_SKIP_UNTIL = {}
_SKIP_SECONDS = 60


def available():
    """A key exists, so Gemini can be chosen explicitly even if Ollama is the default."""
    return bool(api_key())


def enabled():
    """Use Gemini when a key is present, unless LLM_PROVIDER=ollama forces local."""
    if os.environ.get("LLM_PROVIDER", "").strip().lower() == "ollama":
        return False
    return bool(api_key())


# --- request translation ----------------------------------------------------

_SCHEMA_DROP = {"additionalProperties", "$schema", "default", "title", "examples"}


def _clean_schema(node):
    """Strip JSON-Schema keywords Gemini's function schema does not accept."""
    if isinstance(node, dict):
        return {k: _clean_schema(v) for k, v in node.items() if k not in _SCHEMA_DROP}
    if isinstance(node, list):
        return [_clean_schema(item) for item in node]
    return node


def _message_text(message):
    text = message.get("content") or ""
    if not isinstance(text, str):
        text = json.dumps(text)
    calls = message.get("tool_calls") or []
    if calls:
        # Earlier tool calls are replayed as plain text; Gemini would otherwise
        # insist on a matching structured function response for each one.
        described = []
        for call in calls:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            described.append(f"[called {function.get('name')} with {json.dumps(function.get('arguments', {}))}]")
        text = (text + "\n" if text else "") + "\n".join(described)
    if message.get("role") == "tool":
        text = f"Tool result: {text}"
    return text


def build_contents(messages):
    """Ollama-style messages -> (systemInstruction text, Gemini contents)."""
    system, contents = [], []
    for message in messages:
        role = message.get("role")
        text = _message_text(message)
        if role == "system":
            if text:
                system.append(text)
            continue
        gemini_role = "model" if role == "assistant" else "user"
        if not text.strip():
            text = "(empty)"
        if contents and contents[-1]["role"] == gemini_role:
            contents[-1]["parts"].append({"text": text})
        else:
            contents.append({"role": gemini_role, "parts": [{"text": text}]})
    if not contents or contents[0]["role"] != "user":
        contents.insert(0, {"role": "user", "parts": [{"text": "Continue."}]})
    return "\n\n".join(system), contents


def build_body(messages, tools=None, json_mode=False, json_schema=None, max_tokens=None,
               with_thinking_off=True, with_schema=True, model=None):
    system, contents = build_contents(messages)
    config = {"temperature": 0.2}
    if max_tokens:
        config["maxOutputTokens"] = max(int(max_tokens), 64)
    if with_thinking_off and "2.5-flash" in (model or model_name()):
        # Reasoning tokens add seconds of latency and are not needed for
        # retrieval-grounded answers.
        config["thinkingConfig"] = {"thinkingBudget": 0}
    if json_schema or json_mode:
        config["responseMimeType"] = "application/json"
        if json_schema and with_schema:
            config["responseJsonSchema"] = json_schema
    body = {"contents": contents, "generationConfig": config}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if tools:
        declarations = []
        for tool in tools:
            function = tool.get("function", tool)
            declaration = {"name": function["name"], "description": function.get("description", "")}
            if function.get("parameters"):
                declaration["parameters"] = _clean_schema(function["parameters"])
            declarations.append(declaration)
        body["tools"] = [{"functionDeclarations": declarations}]
        body["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
    return body


# --- response translation ---------------------------------------------------

def parse_response(data):
    """Gemini response -> {"message": {"role", "content", "tool_calls"?}}."""
    candidates = data.get("candidates") or []
    if not candidates:
        feedback = data.get("promptFeedback", {})
        raise GeminiError(f"Gemini returned no answer ({feedback.get('blockReason', 'no candidates')}).")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts if "text" in part)
    calls = [
        {"function": {"name": part["functionCall"]["name"],
                      "arguments": part["functionCall"].get("args", {})}}
        for part in parts if "functionCall" in part
    ]
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = calls
    return {"message": message}


# --- transport --------------------------------------------------------------

def _open(model, path, body):
    request = Request(
        f"{API_ROOT}/models/{model}:{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key()},
    )
    return urlopen(request, timeout=STREAM_TIMEOUT if "stream" in path.lower() else REQUEST_TIMEOUT)


def _error_text(error):
    try:
        detail = json.loads(error.read()).get("error", {}).get("message", "")
    except Exception:
        detail = ""
    return f"Gemini HTTP {error.code}: {detail[:200]}"


def _try_model(model, path, make_body):
    """One model: retry briefly on rate limits, retry plainer on a 400."""
    last = None
    for options in (dict(), dict(with_thinking_off=False, with_schema=False)):
        for delay in (0, 2):
            if delay:
                time.sleep(delay)
            try:
                return _open(model, path, make_body(**options))
            except HTTPError as error:
                last = GeminiError(_error_text(error))
                last.code = error.code
                if error.code == 429:
                    continue  # brief back-off, then retry the same request
                if error.code == 400:
                    break  # probably an unsupported optional setting: try plainer
                raise last from error
            except (URLError, TimeoutError, OSError) as error:
                failure = GeminiError(f"Could not reach Gemini: {error}")
                failure.code = None
                raise failure from error
    raise last or GeminiError("Gemini request failed.")


def _post(path, make_body):
    """Try each configured model in turn; the first that answers wins."""
    errors = []
    now = time.time()
    chain = [m for m in model_chain() if _SKIP_UNTIL.get(m, 0) <= now] or model_chain()
    for model in chain:
        def body_for(model=model, **options):
            return make_body(model=model, **options)
        try:
            return _try_model(model, path, body_for)
        except GeminiError as error:
            errors.append(f"{model}: {error}")
            code = getattr(error, "code", None)
            if code in (None, 404, 429, 500, 503, 504):
                _SKIP_UNTIL[model] = time.time() + _SKIP_SECONDS
                continue  # overloaded / retired / unreachable: try the next model
            raise
    raise GeminiError("; ".join(errors))


def call(messages, tools=None, json_mode=False, json_schema=None, max_tokens=None):
    """Non-streaming completion, Ollama-shaped result."""
    def make_body(**options):
        return build_body(messages, tools, json_mode, json_schema, max_tokens, **options)
    with _post("generateContent", make_body) as response:
        return parse_response(json.loads(response.read()))


def read_image(prompt, image_bytes, mime_type="image/jpeg", max_tokens=2000):
    """Ask Gemini a question about one image (a scanned page); returns plain text."""
    import base64

    def make_body(**options):
        return {
            "contents": [{"role": "user", "parts": [
                {"text": prompt},
                {"inlineData": {"mimeType": mime_type, "data": base64.b64encode(image_bytes).decode()}},
            ]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": max_tokens},
        }
    with _post("generateContent", make_body) as response:
        return parse_response(json.loads(response.read()))["message"]["content"].strip()


def call_streaming(messages, on_token, max_tokens=None):
    """Streaming plain-text completion; on_token gets each new piece of text."""
    def make_body(**options):
        return build_body(messages, None, False, None, max_tokens, **options)
    parts = []
    with _post("streamGenerateContent?alt=sse", make_body) as response:
        for raw in response:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                chunk = json.loads(payload)
            except json.JSONDecodeError:
                continue
            for candidate in chunk.get("candidates", []):
                for part in (candidate.get("content") or {}).get("parts", []):
                    piece = part.get("text")
                    if piece:
                        parts.append(piece)
                        on_token(piece)
    if not parts:
        raise GeminiError("Gemini returned an empty answer.")
    return {"message": {"role": "assistant", "content": "".join(parts)}}
