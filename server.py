import envfile

envfile.load()

import io
import json
import logging
import os
import queue
import re
import threading
import time
from pathlib import Path
from urllib.request import Request, urlopen
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import accounts
from alerts import custom_rules
import auth_routes
import chat_store
import replay
import threats
import webguard
import schematic
import well_logs
import drilling_calc
import equations
import llm_gemini
from integrations import approvals, registry
from agent import run_agent
from rag import progress, warmup
from rag.embeddings import EmbeddingError
from rag.indexer import delete_document, ingest_document, store_uploaded_document
from rag.overview import build_overview
from rag.indexing_jobs import get_indexing_job, start_indexing_job
from rag.settings import DOCUMENTS_DIR
from rag.structured_store import get_active_document, get_document_by_name, list_documents, set_active_document


logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("llama_chat")

# Local Ollama endpoint and model used by both frontends.
OLLAMA_URL = "http://127.0.0.1:11434"
# Qwen2.5 follows grounding/JSON-schema instructions more reliably than
# llama3.2 at the same size, which matters most for FINAL_PROMPT compliance.
MODEL = "qwen2.5:3b"
WEB_ROOT = Path(__file__).parent / "web"


# Measured ~6.8 tokens/sec for qwen2.5:3b on this CPU-only machine. Simple
# factual lookups now skip the LLM entirely (see _format_simple_lookup_answer
# in agent/response.py), so this cap only ever applies to genuinely complex
# questions that need real synthesis — cutting those off mid-sentence just
# makes them useless, so this leaves real room to finish instead of
# optimizing for a fast-path case that no longer reaches this code at all.
MAX_RESPONSE_TOKENS = 300


def call_ollama(messages, tools=None, json_mode=False, json_schema=None, max_tokens=MAX_RESPONSE_TOKENS):
    """Send chat messages and optional tool or JSON schemas to local Ollama."""
    # Send the conversation and optional function definitions to Ollama.
    body = {
        "model": MODEL, "messages": messages, "stream": False, "keep_alive": "30m",
        "options": {"num_predict": max_tokens},
    }
    if tools:
        body["tools"] = tools
    if json_schema:
        body["format"] = json_schema
    elif json_mode:
        body["format"] = "json"
    request = Request(
        f"{OLLAMA_URL}/api/chat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=300) as response:
        return json.loads(response.read())


def call_ollama_streaming(messages, on_token, max_tokens=MAX_RESPONSE_TOKENS):
    """Stream a plain-text completion, calling on_token for each piece.

    Returns the same {"message": {"content": ...}} shape as call_ollama so the
    agent code that consumes the final answer needs no changes.
    """
    body = {
        "model": MODEL, "messages": messages, "stream": True, "keep_alive": "30m",
        "options": {"num_predict": max_tokens},
    }
    request = Request(
        f"{OLLAMA_URL}/api/chat",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    parts = []
    with urlopen(request, timeout=300) as response:
        for line in response:
            if not line.strip():
                continue
            chunk = json.loads(line)
            piece = (chunk.get("message") or {}).get("content") or ""
            if piece:
                parts.append(piece)
                on_token(piece)
            if chunk.get("done"):
                break
    return {"message": {"role": "assistant", "content": "".join(parts)}}


def resolve_provider(requested=None):
    """Which backend answers: an explicit choice wins when usable, else the default."""
    if requested == "ollama":
        return "ollama"
    if requested == "gemini":
        return "gemini" if llm_gemini.available() else "ollama"
    return "gemini" if llm_gemini.enabled() else "ollama"


def call_llm(messages, tools=None, json_mode=False, json_schema=None,
             max_tokens=MAX_RESPONSE_TOKENS, provider=None, used=None):
    """Gemini or Ollama per request, falling back to Ollama if Google can't be used.

    used, when given, records which backend actually answered.
    """
    if resolve_provider(provider) == "gemini":
        try:
            result = llm_gemini.call(messages, tools, json_mode, json_schema, max_tokens)
            if used is not None:
                used["provider"] = "gemini"
            return result
        except llm_gemini.GeminiError as error:
            log.warning("Gemini call failed (%s); falling back to Ollama", error)
    if used is not None:
        used["provider"] = "ollama"
    return call_ollama(messages, tools, json_mode, json_schema, max_tokens)


def call_llm_streaming(messages, on_token, max_tokens=MAX_RESPONSE_TOKENS, provider=None, used=None):
    """Streamed answer from the chosen backend; Ollama if Gemini fails before any output."""
    if resolve_provider(provider) == "gemini":
        emitted = []

        def tracked(piece):
            emitted.append(piece)
            on_token(piece)

        try:
            result = llm_gemini.call_streaming(messages, tracked, max_tokens)
            if used is not None:
                used["provider"] = "gemini"
            return result
        except llm_gemini.GeminiError as error:
            if emitted:
                raise  # part of the answer is already on screen; don't restart it
            log.warning("Gemini streaming failed (%s); falling back to Ollama", error)
    if used is not None:
        used["provider"] = "ollama"
    return call_ollama_streaming(messages, on_token, max_tokens)


def provider_info():
    gemini_ready = llm_gemini.available()
    return {
        "status": "ok",
        # Shown by default in the header; the UI switches it when the user picks a backend.
        "provider": "Google Gemini" if resolve_provider() == "gemini" else "Ollama",
        "model": llm_gemini.model_name() if resolve_provider() == "gemini" else MODEL,
        "local": resolve_provider() != "gemini",
        "default": resolve_provider(),
        "providers": [
            {"id": "gemini", "label": "Google Gemini", "model": llm_gemini.model_name(),
             "available": gemini_ready, "local": False},
            {"id": "ollama", "label": "Ollama", "model": MODEL, "available": True, "local": True},
        ],
    }


def _flag_threat(http, messages, document):
    """Alert the security channel when the latest question looks like an attack. Never affects the answer."""
    try:
        question = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        user = accounts.user_for_session(http.cookies.get(auth_routes.COOKIE)) if accounts.enabled() else None
        who = user["email"] if user else f"unsigned-in browser ({http.client.host if http.client else 'unknown address'})"
        threats.check(question, who, document)
    except Exception:
        log.exception("Threat flagging failed; continuing")


def _named_other_report(question, source_document):
    """The indexed report a question names when it is not the selected one, else None."""
    if not source_document or source_document == drilling_calc.DRILLING_SOURCE:
        return None
    from agent.planning import _match_indexed_document
    named = _match_indexed_document(question)
    return named if named and named != source_document else None


def _well_log_reply(messages, source_document=None):
    """Answer a question about an uploaded LAS well log straight from the file (no model), else None."""
    try:
        question = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        calc = drilling_calc.reply_payload(question)
        if calc is not None:
            return calc
        other = _named_other_report(question, source_document)
        if other:
            return {
                "message": (f"Your question names {other}, but {source_document} is the report selected. "
                            f"I answer from the selected report only, so select {other} and ask again."),
                "plan": [], "followups": [], "provider_used": "code",
                "confidence": {"level": "high", "reason": "No search was run: the named report is not the selected one."},
            }
        if source_document == drilling_calc.DRILLING_SOURCE:
            return drilling_calc.help_payload()
        return well_logs.reply_payload(question, source_document)
    except Exception:
        log.exception("Well log lookup failed; falling back to the normal agent")
        return None


def chat_response(messages, mode="llm", source_document=None, provider=None):
    """Run the shared agent workflow for a conversation."""
    log_reply = _well_log_reply(messages, source_document)
    if log_reply is not None:
        return 200, log_reply
    used = {}

    def caller(*args, **kwargs):
        return call_llm(*args, provider=provider, used=used, **kwargs)

    status, result = run_agent(
        messages, caller, mode, source_document=source_document,
        hosted=resolve_provider(provider) == "gemini",
    )
    if status == 200 and used.get("provider"):
        result["provider_used"] = used["provider"]
    return status, result


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    chat_id: UUID
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    mode: Literal["smart", "llm"] = "llm"
    # Set when the UI has the user chatting about one specific selected
    # report (the new per-file chat flow) rather than inferring the report
    # from the question's own wording - see run_agent's source_document.
    source_document: str | None = None
    # Which model backend answers this question; None uses the server default.
    provider: Literal["gemini", "ollama"] | None = None
    # "langgraph" answers with the LangGraph version of the agent (langchain_variant/pure.py).
    engine: Literal["standard", "langgraph"] = "standard"


app = FastAPI(title="LMKR Well Report Assistant API")
app.add_middleware(webguard.WebGuard)  # security headers and rate limits
app.middleware("http")(auth_routes.guard)
app.include_router(auth_routes.router)


@app.on_event("startup")
def _warm_up_models():
    warmup.start_in_background()


class SaveChatRequest(BaseModel):
    client_id: UUID
    document: str = Field(min_length=1, max_length=300)
    messages: list[dict] = Field(max_length=chat_store.MAX_MESSAGES)


def _chat_owner(http: Request, client_id: UUID) -> str:
    """Whose chats these are: the signed-in person (so they follow them to any browser or device),
    or, with sign-in off, the browser's own id."""
    user = accounts.user_for_session(http.cookies.get(auth_routes.COOKIE)) if accounts.enabled() else None
    return f"user:{user['email']}" if user else str(client_id)


@app.put("/api/chats/{chat_id}")
def save_chat(chat_id: UUID, request: SaveChatRequest, http: Request):
    """Save (replace) one chat. A chat belongs to the person who created it."""
    try:
        count = chat_store.save_chat(str(chat_id), _chat_owner(http, request.client_id), request.document, request.messages)
    except chat_store.ChatOwnershipError:
        raise HTTPException(status_code=403, detail="This chat belongs to another browser.")
    return {"saved": count}


@app.get("/api/chat-bootstrap")
def chat_bootstrap(client_id: UUID, http: Request):
    """All of this person's chat list plus each report's latest chat, in one request."""
    return chat_store.bootstrap(_chat_owner(http, client_id))


@app.get("/api/chats")
def list_saved_chats(client_id: UUID, http: Request, document: str | None = None):
    return {"chats": chat_store.list_chats(_chat_owner(http, client_id), document)}


@app.get("/api/chats/{chat_id}")
def get_saved_chat(chat_id: UUID, client_id: UUID, http: Request):
    chat = chat_store.get_chat(str(chat_id), _chat_owner(http, client_id))
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return chat


@app.delete("/api/chats/{chat_id}")
def delete_saved_chat(chat_id: UUID, client_id: UUID, http: Request):
    if not chat_store.delete_chat(str(chat_id), _chat_owner(http, client_id)):
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {"status": "deleted"}


_last_warm = [0.0]


def _ping_gemini():
    try:
        llm_gemini.call([{"role": "user", "content": "ok"}], max_tokens=5)
    except Exception as error:
        log.info("Gemini warm-up ping failed (%s); the first question will find a working model", error)


@app.post("/api/warm")
def warm_provider():
    """Called when a chat is opened: one tiny request (no user data) so an overloaded
    Gemini model is noticed now and skipped, instead of costing the first question time."""
    now = time.time()
    if resolve_provider(None) != "gemini" or now - _last_warm[0] < 45:
        return {"warmed": False}
    _last_warm[0] = now
    threading.Thread(target=_ping_gemini, name="gemini-ping", daemon=True).start()
    return {"warmed": True}


@app.get("/api/integrations")
def integrations_overview(http: Request):
    """Which outside services (MCP servers) are set up, without connecting to them."""
    auth_routes._admin(http)  # admins only
    return {"services": registry.overview()}


class SwitchRequest(BaseModel):
    on: bool


@app.post("/api/integrations/{service_id}/switch")
def integrations_switch(service_id: str, request: SwitchRequest, http: Request):
    """Turn alerts to one service on or off. Remembered in the data folder, so the MCP server follows it too."""
    auth_routes._admin(http)  # admins only
    try:
        return registry.set_switch(service_id, request.on)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown service.")


def _approval_state():
    return {"ask": approvals.required(), "pending": approvals.pending()}


@app.get("/api/alerts/pending")
def alerts_pending(http: Request):
    """Alerts waiting for a person to approve (only when 'ask before sending' is on)."""
    auth_routes._admin(http)  # admins only
    return _approval_state()


@app.post("/api/alerts/approval")
def alerts_approval(request: SwitchRequest, http: Request):
    """Turn 'ask before sending' on or off. Shared with the MCP server and CLI."""
    auth_routes._admin(http)  # admins only
    approvals.set_required(request.on)
    return _approval_state()


@app.post("/api/alerts/pending/{alert_id}/send")
def alerts_send(alert_id: str, http: Request):
    auth_routes._admin(http)  # admins only
    if approvals.approve(alert_id) is None:
        raise HTTPException(status_code=404, detail="That alert is no longer waiting.")
    return _approval_state()


@app.post("/api/alerts/pending/{alert_id}/dismiss")
def alerts_dismiss(alert_id: str, http: Request):
    auth_routes._admin(http)  # admins only
    if approvals.dismiss(alert_id) is None:
        raise HTTPException(status_code=404, detail="That alert is no longer waiting.")
    return _approval_state()


class RuleRequest(BaseModel):
    section: str = Field(max_length=100)
    field: str = Field(max_length=100)
    op: str = Field(max_length=10)
    value: str = Field(max_length=100)
    severity: str = "warning"
    name: str = Field(default="", max_length=100)


@app.get("/api/alert-rules")
def alert_rules_list(http: Request):
    auth_routes._admin(http)
    return {"rules": custom_rules.list_rules(), "fields": custom_rules.fields(), "ops": custom_rules.OPS}


@app.post("/api/alert-rules")
def alert_rules_add(body: RuleRequest, http: Request):
    auth_routes._admin(http)
    try:
        return custom_rules.add_rule(body.section, body.field, body.op, body.value, body.severity, body.name)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.post("/api/alert-rules/preview")
def alert_rules_preview(body: RuleRequest, http: Request):
    auth_routes._admin(http)
    try:
        return custom_rules.preview(body.model_dump(exclude={"name"}))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.post("/api/alert-rules/{rule_id}/switch")
def alert_rules_switch(rule_id: str, request: SwitchRequest, http: Request):
    auth_routes._admin(http)
    if not custom_rules.set_enabled(rule_id, request.on):
        raise HTTPException(status_code=404, detail="Rule not found.")
    return {"ok": True}


@app.delete("/api/alert-rules/{rule_id}")
def alert_rules_delete(rule_id: str, http: Request):
    auth_routes._admin(http)
    if not custom_rules.delete_rule(rule_id):
        raise HTTPException(status_code=404, detail="Rule not found.")
    return {"ok": True}


class EquationVariable(BaseModel):
    symbol: str = Field(max_length=21)
    label: str = Field(default="", max_length=60)
    unit: str = Field(default="", max_length=20)
    default: str | float | None = None
    alts: str = Field(default="", max_length=200)


class EquationRequest(BaseModel):
    name: str = Field(max_length=80)
    formula: str = Field(max_length=300)
    variables: list[EquationVariable] = Field(max_length=30)
    keywords: str = Field(max_length=300)
    result_unit: str = Field(default="", max_length=20)
    notes: str = Field(default="", max_length=300)
    test_values: dict[str, str | float] = {}


@app.get("/api/equations")
def equations_public():
    """The enabled equations (any signed-in person): Drilling engineer mode shows them as examples."""
    return {"equations": [{"id": e["id"], "name": e["name"], "formula": e["formula"], "variables": e["variables"],
                           "result_unit": e["result_unit"], "example": e.get("example") or f"Calculate {e['name']}"}
                          for e in equations.list_equations(enabled_only=True)]}


@app.get("/api/equation-settings")
def equations_admin_list(http: Request):
    auth_routes._admin(http)
    return {"equations": equations.list_equations(), "functions": sorted(equations.FUNCTIONS)}


@app.post("/api/equation-settings")
def equations_admin_add(body: EquationRequest, http: Request):
    auth_routes._admin(http)
    try:
        return equations.add_equation(body.name, body.formula, [v.model_dump() for v in body.variables],
                                      body.keywords, body.result_unit, body.notes)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.put("/api/equation-settings/{equation_id}")
def equations_admin_edit(equation_id: str, body: EquationRequest, http: Request):
    auth_routes._admin(http)
    try:
        return equations.update_equation(equation_id, body.name, body.formula, [v.model_dump() for v in body.variables],
                                         body.keywords, body.result_unit, body.notes)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except KeyError:
        raise HTTPException(status_code=404, detail="Equation not found.")


@app.post("/api/equation-settings/test")
def equations_admin_test(body: EquationRequest, http: Request):
    auth_routes._admin(http)
    try:
        return equations.test_equation(body.name, body.formula, [v.model_dump() for v in body.variables],
                                       body.keywords, body.test_values)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.post("/api/equation-settings/{equation_id}/switch")
def equations_admin_switch(equation_id: str, request: SwitchRequest, http: Request):
    auth_routes._admin(http)
    if not equations.set_enabled(equation_id, request.on):
        raise HTTPException(status_code=404, detail="Equation not found.")
    return {"ok": True}


@app.delete("/api/equation-settings/{equation_id}")
def equations_admin_delete(equation_id: str, http: Request):
    auth_routes._admin(http)
    try:
        removed = equations.delete_equation(equation_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if not removed:
        raise HTTPException(status_code=404, detail="Equation not found.")
    return {"ok": True}


@app.post("/api/integrations/{service_id}/check")
def integrations_check(service_id: str, http: Request):
    """Connect to one service's MCP server and list its tools. Sends nothing to the service."""
    auth_routes._admin(http)  # admins only
    try:
        return registry.check(service_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown service.")


@app.get("/health")
def health():
    """Return the API health status and configured model name."""
    return provider_info()


@app.post("/api/chat")
def chat(request: ChatRequest, http: Request):
    """Validate a chat request, run the agent, and return its response."""
    messages = [message.model_dump() for message in request.messages]
    if not any(message["role"] == "user" for message in messages):
        raise HTTPException(status_code=422, detail="At least one user message is required.")
    _flag_threat(http, messages, request.source_document)

    status, result = chat_response(
        messages, request.mode, source_document=request.source_document, provider=request.provider
    )
    if status != 200:
        return JSONResponse(status_code=status, content=result)
    return {"chat_id": str(request.chat_id), **result}


@app.post("/api/chat/stream")
def chat_stream(request: ChatRequest, http: Request):
    """Same agent as /api/chat, but reports each stage and streams the answer.

    Server-sent events: {"type": "stage"|"token"|"done"|"error", ...}.
    """
    messages = [message.model_dump() for message in request.messages]
    if not any(message["role"] == "user" for message in messages):
        raise HTTPException(status_code=422, detail="At least one user message is required.")
    _flag_threat(http, messages, request.source_document)

    events = queue.Queue()
    streamed_started = []

    def on_stage(stage, detail=None):
        events.put({"type": "stage", "stage": stage, "detail": detail})

    def on_token(piece):
        if not streamed_started:
            streamed_started.append(True)
            on_stage("streaming", "Writing the answer")
        events.put({"type": "token", "text": piece})

    used = {}

    def caller(msgs, tools=None, json_mode=False, json_schema=None, max_tokens=MAX_RESPONSE_TOKENS):
        # Planner / tool-selection / self-check calls need structured output
        # and stay non-streaming; only the plain final answer is streamed.
        if tools or json_mode or json_schema:
            return call_llm(msgs, tools, json_mode, json_schema, max_tokens,
                            provider=request.provider, used=used)
        return call_llm_streaming(msgs, on_token, max_tokens, provider=request.provider, used=used)

    def work():
        progress.set_listener(on_stage)
        try:
            log_reply = _well_log_reply(messages, request.source_document)
            if log_reply is not None:
                events.put({"type": "done", "chat_id": str(request.chat_id), "streamed": False,
                            "provider_used": "code", **log_reply})
                return
            hosted = resolve_provider(request.provider) == "gemini"
            if request.engine == "langgraph":
                from langchain_variant.pure import run_pure
                status, result = run_pure(messages, request.source_document, hosted, on_token, used)
            else:
                status, result = run_agent(
                    messages, caller, request.mode, source_document=request.source_document, hosted=hosted,
                )
            if status != 200:
                events.put({"type": "error", "error": result.get("error", "The chat request failed.")})
            else:
                events.put({
                    "type": "done", "chat_id": str(request.chat_id),
                    "streamed": bool(streamed_started),
                    "provider_used": used.get("provider"), **result,
                })
        except Exception as error:
            log.exception("Streaming chat failed")
            events.put({"type": "error", "error": str(error)})
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def generate():
        while True:
            event = events.get()
            if event is None:
                break
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        generate(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/langgraph")
def langgraph_structure():
    """Nodes and edges of the LangGraph engine, for the in-app graph viewer."""
    from langchain_variant.studio import graph
    drawn = graph.get_graph()
    return {
        "nodes": [node for node in drawn.nodes],
        "edges": [{"from": e.source, "to": e.target, "conditional": bool(e.conditional)} for e in drawn.edges],
    }


@app.post("/api/chat/langchain")
def chat_langchain(request: ChatRequest, http: Request):
    """Same question through the LangGraph version of the agent (langchain_variant/pure.py).

    Uses the same model call, tools, page-aware search and vision reading as /api/chat,
    so the two engines can be compared on orchestration alone.
    """
    messages = [message.model_dump() for message in request.messages]
    if not messages or messages[-1]["role"] != "user":
        raise HTTPException(status_code=422, detail="The last message must be from the user.")
    _flag_threat(http, messages, request.source_document)
    code_reply = _well_log_reply(messages, request.source_document)
    if code_reply is not None:  # logs and equations are computed in code by both engines
        return {"chat_id": str(request.chat_id), "provider_used": "code", **code_reply}
    from langchain_variant.pure import run_pure
    used = {}
    status, result = run_pure(messages, request.source_document,
                              resolve_provider(request.provider) == "gemini", None, used)
    if status != 200:
        return JSONResponse(status_code=status, content=result)
    return {"chat_id": str(request.chat_id), "provider_used": used.get("provider"), **result}


class TableExport(BaseModel):
    title: str = Field(default="Results", max_length=80)
    columns: list[str] = Field(min_length=1, max_length=60)
    rows: list[list[str | int | float | None]] = Field(max_length=5000)


@app.post("/api/export/xlsx")
def export_xlsx(table: TableExport):
    """Turn an answer's table into a real .xlsx file (numbers stay numeric)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    def cell(value):
        # "10,000.00" -> 10000.0 so Excel can sort and sum the column.
        if isinstance(value, str):
            try:
                return float(value.replace(",", ""))
            except ValueError:
                return value
        return value

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = (re.sub(r"[\[\]:*?/\\]", " ", table.title).strip() or "Results")[:31]
    sheet.append(table.columns)
    for cell_ in sheet[1]:
        cell_.font = Font(bold=True)
    for row in table.rows:
        sheet.append([cell(value) for value in row])
    for index, column in enumerate(table.columns, start=1):
        widest = max([len(str(column))] + [len(str(row[index - 1])) for row in table.rows if index - 1 < len(row)])
        sheet.column_dimensions[get_column_letter(index)].width = min(widest + 2, 60)
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    filename = re.sub(r"[^A-Za-z0-9_-]+", "_", table.title).strip("_") or "results"
    return Response(
        buffer.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
    )


@app.get("/api/logs")
def list_well_logs():
    """LAS well logs that have been uploaded."""
    return {"logs": well_logs.list_logs()}


@app.post("/api/logs")
async def upload_well_log(http: Request, file: UploadFile = File(...)):
    """Save one LAS well log (admins only). It is checked before anything is stored."""
    auth_routes._admin(http)
    content = await file.read(well_logs.MAX_LAS_BYTES + 1)
    try:
        return well_logs.save_las(file.filename or "", content)
    except FileExistsError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except well_logs.LasError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/logs/{name}")
def well_log_chart(name: str):
    """Depth and curve values of one log, for the log chart."""
    try:
        return well_logs.chart_data(name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown log.")
    except well_logs.LasError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/logs/{name}/csv")
def well_log_csv(name: str, top: float | None = None, base: float | None = None):
    """The log's curve values as a CSV download, all samples, optionally between two depths."""
    try:
        text = well_logs.csv_text(name, top, base)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown log.")
    except well_logs.LasError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    stem = Path(name).stem or "well_log"
    return Response(text, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})


@app.delete("/api/logs/{name}")
def delete_well_log(name: str, http: Request):
    auth_routes._admin(http)
    try:
        well_logs.delete_las(name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown log.")
    except well_logs.LasError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"status": "deleted", "name": name}


@app.get("/api/documents")
def list_indexed_documents():
    """List indexed reports and which one answers a question that names none."""
    documents = list_documents()
    active = get_active_document()
    return {
        "documents": [
            {
                "source_name": item["source_name"],
                "vector_indexed": bool(item["vector_indexed"]),
                "active": item["source_name"] == active,
            }
            for item in documents
        ],
    }


@app.post("/api/documents")
async def upload_document(http: Request, file: UploadFile = File(...)):
    """Save and index one PDF/DOCX, refusing to overwrite a different same-name report."""
    auth_routes._admin(http)  # admins only
    content = await file.read(50 * 1024 * 1024 + 1)
    if len(content) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Files must be 50 MB or smaller.")
    try:
        saved = store_uploaded_document(file.filename or "", content)
        if saved["status"] == "duplicate_name":
            raise HTTPException(status_code=409, detail=saved["message"])
        source_path = saved.get("path")
        if saved["status"] == "already_exists":
            # An identical saved file may not have completed indexing previously.
            source_path = str((DOCUMENTS_DIR / saved["source_document"]).resolve())
        set_active_document(source_path)
        indexed = ingest_document(source_path)
        return {**saved, "indexing": indexed}
    except HTTPException:
        raise
    except EmbeddingError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/documents/jobs", status_code=202)
async def start_document_indexing(http: Request, file: UploadFile = File(...)):
    """Save a report and start indexing in the background for progress polling."""
    auth_routes._admin(http)  # admins only
    content = await file.read(50 * 1024 * 1024 + 1)
    if len(content) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Files must be 50 MB or smaller.")
    try:
        saved = store_uploaded_document(file.filename or "", content)
        if saved["status"] == "duplicate_name":
            raise HTTPException(status_code=409, detail=saved["message"])
        source_path = saved.get("path")
        if saved["status"] == "already_exists":
            source_path = str((DOCUMENTS_DIR / saved["source_document"]).resolve())
        set_active_document(source_path)
        job = start_indexing_job(source_path)
        return {**saved, "indexing": job}
    except HTTPException:
        raise
    except EmbeddingError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/documents/{source_name}/overview")
def document_overview(source_name: str):
    """Page/table counts, key facts and starter questions for one indexed report."""
    overview = build_overview(source_name)
    if overview is None:
        raise HTTPException(status_code=404, detail="That report is not indexed.")
    return overview


@app.get("/api/documents/{source_name}/schematic")
def document_schematic(source_name: str):
    """Casing, perforations, plugs and cuts of one report, with page numbers, for the well schematic."""
    if get_document_by_name(source_name) is None:
        raise HTTPException(status_code=404, detail="Unknown report.")
    return schematic.build_schematic(source_name)


@app.get("/api/documents/{source_name}/replay")
def document_replay(source_name: str):
    """The dated operations log of one report as a timeline, or why there is none."""
    try:
        return replay.build_replay(source_name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown report.")
    except Exception as error:  # an unreadable PDF must not take the page down
        log.exception("Replay failed for %s", source_name)
        raise HTTPException(status_code=422, detail="This report could not be read for a replay.") from error


class ReplayAsk(BaseModel):
    document: str = Field(min_length=1, max_length=300)
    minute: int = Field(ge=0, le=10_000_000)
    question: str = Field(min_length=2, max_length=500)
    provider: str | None = None


@app.post("/api/replay/ask")
def replay_ask(request: ReplayAsk):
    """Answer a question about one moment of the replay using only the rows known by then."""
    try:
        timeline = replay.build_replay(request.document)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown report.")
    if not timeline.get("available"):
        raise HTTPException(status_code=422, detail=timeline.get("reason") or "No replay for this report.")
    used = {}
    try:
        result = replay.ask(timeline, request.minute, request.question,
                            lambda *a, **k: call_llm(*a, provider=request.provider, used=used, **k))
    except Exception as error:
        log.exception("Replay question failed")
        raise HTTPException(status_code=503, detail="The model could not answer right now.") from error
    result["provider_used"] = used.get("provider")
    return result


@app.delete("/api/documents/{source_name}")
def delete_indexed_document(source_name: str, http: Request):
    """Remove one report's file, vectors, and structured rows entirely."""
    auth_routes._admin(http)  # admins only
    try:
        delete_document(source_name)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    try:
        chat_store.delete_for_document(source_name)
    except Exception:
        log.exception("Could not remove the saved chats of %s", source_name)
    return {"status": "deleted", "source_document": source_name}


@app.get("/api/documents/jobs/{job_id}")
def document_indexing_status(job_id: str):
    """Return indexing stage and percentage for a previously submitted upload."""
    job = get_indexing_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Indexing job not found; restart the upload to retry.")
    return job


# Serve raw report files so a cited page can be opened directly (e.g.
# /reports/Report.pdf#page=12 jumps straight to that page in the browser's
# built-in PDF viewer).
app.mount("/reports", StaticFiles(directory=DOCUMENTS_DIR), name="reports")

# Serve the existing browser UI from the same origin as the API.
app.mount("/", StaticFiles(directory=WEB_ROOT, html=True), name="web")
