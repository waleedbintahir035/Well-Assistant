"""LangChain tool-calling agent - the LangChain equivalent of agent/__init__.py.

Uses LangGraph's prebuilt create_react_agent, not langchain.agents.
AgentExecutor - that legacy entry point was removed from current `langchain`
releases (langchain.agents no longer exports AgentExecutor /
create_tool_calling_agent at all as of the 1.0 line), and LangGraph's
version is the one the project itself now points people to.

Testing on 2026-11-23 found the LLM-writes-the-final-answer loop below
unreliable on its own: across several tries it called the wrong tool,
rambled through an entire tool result instead of answering, returned
confident non-answers, and once stated a wrong value with a citation that
made it look trustworthy. Every one of those is the exact failure class
agent/response.py's deterministic formatters exist to prevent in your real
Smart Search mode. So run_langchain_agent() now tries that path FIRST,
reusing _format_simple_lookup_answer from agent/response.py directly
(not reimplemented - same function, same filters, so there is no risk of
this drifting out of sync with your real Smart Search behavior) against
results from this module's own LangChain search_knowledge tool. Only when
that returns None (an explanatory question, or no clean single-fact match)
does it fall through to the full LangGraph tool-calling loop + repair pass
below, which remains a fair comparison against your LLM Search mode only -
it still has none of Smart Search's protections.

Everything here reuses your real local Ollama server and your real tool
functions (via tools.py) - nothing is mocked or reimplemented.
"""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_ollama import ChatOllama
from langgraph.prebuilt import create_react_agent

from agent.planning import _wants_well_document
from agent.response import _format_simple_lookup_answer
from rag.settings import OLLAMA_URL
from .tools import ALL_TOOLS
from .tools import search_knowledge as _search_knowledge_tool

MODEL = "qwen2.5:3b"

# A condensed version of agent/config.py's FINAL_PROMPT. The full original
# assumes a separate planning phase already happened and tool results are
# handed to it as a finished JSON blob; here the same model plans, calls
# tools, and answers in one loop, so the prompt is simplified to describe
# that loop instead.
#
# The extract_well_data paragraph exists because, without it, a small local
# model will sometimes reach for "extract everything" on an ordinary
# question (e.g. "what is the well name?") and then answer from whatever
# parsing warnings came back instead of the actual value - agent/planning.py
# prevents this in the hand-written agent with a regex gate
# (WELL_EXTRACTION_PATTERN) that only allows extract_well_data onto the plan
# when the user's own words ask to extract/export the report; a prompt
# instruction is a weaker, best-effort version of that same gate.
SYSTEM_PROMPT = """You are a local assistant for querying uploaded well/
drilling reports. Use the available tools to look up real data before
answering - never guess a report value. Cite the filename and page number
when you state something a search tool returned. If a tool found nothing,
say so plainly instead of hedging. For a single factual value, answer in
one short sentence.
For an ordinary question about a report's contents (a name, a depth, a
date, an explanation, anything the user actually asked about), always use
search_well_data and/or search_knowledge. Only use extract_well_data when
the user explicitly asks to extract, export, or dump the entire report as
JSON/data - never as a way to answer a normal question, and never report
its internal parsing warnings as if they were the answer.
Never summarize everything a tool returned. A tool result can contain many
unrelated section headings or records alongside the one the user actually
asked about - pick out only the specific fact requested and state it
directly; do not describe, list, or summarize the rest of the tool output.
You are not only a report assistant - get_weather and calculate are also
available and must be used for weather and arithmetic questions. A weather
question is never answered from the report or from your own knowledge;
always call get_weather for it, even though this prompt is mostly about
reports. Likewise always call calculate for arithmetic instead of
computing it yourself."""

# A second, tool-free pass over the agent's own draft answer - the LangGraph
# equivalent of agent/__init__.py's repair step (the "Review this draft..."
# call after a failed self-check). Testing showed the first pass can still
# ramble through an entire tool result instead of answering (e.g. summarizing
# every section heading instead of stating the well name that was in there).
# This asks the same model to compress its own draft down to the specific
# answer, without re-running any tools.
#
# Bug found 2026-11-24: the first version of this prompt ("review this
# draft...") made the model describe the draft instead of being the answer -
# e.g. replying "The draft answer does not provide any specific information
# about the weather in Lahore" instead of either the weather or a plain "I
# couldn't get it." Reworded below to explicitly forbid talking about the
# draft at all; it must always output only what the user should read.
REPAIR_PROMPT = """You will be shown a question and a draft answer to it.
Output ONLY the text the user should see as the final answer - never
describe, critique, or refer to "the draft" itself. If the draft already
states the specific fact requested, in one or two sentences with no
unrelated summary, output it unchanged. Otherwise, rewrite it as a direct
answer using only information already present in the draft, inventing
nothing new. If the draft shows the information was not found or a tool
failed, write one plain sentence saying so as if you were answering
directly, e.g. "I couldn't get the weather for Lahore." - never a sentence
about what the draft does or does not contain."""


def _build_agent():
    # num_predict matches agent/config.py's MAX_FINAL_ANSWER_TOKENS - without
    # it, ChatOllama has no output-length cap at all, and an uncapped local
    # 3B model on CPU can take several minutes to decide to stop generating.
    llm = ChatOllama(model=MODEL, base_url=OLLAMA_URL, temperature=0, num_predict=800)
    # create_react_agent builds the whole tool-calling loop for you: model
    # sees the tool list -> decides whether to call one -> the graph runs it
    # and feeds the result back as a ToolMessage -> repeat -> the model
    # eventually replies with plain text instead of a tool call and the
    # graph stops. That loop is the direct equivalent of agent/__init__.py's
    # plan -> execute -> answer steps, just collapsed into one
    # framework-managed cycle instead of three explicit phases you wrote by
    # hand. `prompt` here becomes the system message prepended to every run.
    return create_react_agent(llm, ALL_TOOLS, prompt=SYSTEM_PROMPT)


def _to_langchain_messages(messages):
    """Convert the app's {"role": ..., "content": ...} history into
    LangChain message objects, same shape server.py already stores.
    """
    converted = []
    for message in messages:
        role, content = message.get("role"), message.get("content", "")
        if role == "user":
            converted.append(HumanMessage(content=content))
        elif role == "assistant":
            converted.append(AIMessage(content=content))
        elif role == "system":
            converted.append(SystemMessage(content=content))
    return converted


def _repair_answer(question, draft):
    """Ask the model to compress its own draft down to the specific fact asked.

    Plain chat call, no tools - the agent already gathered evidence, this
    step only reshapes the wording, so it stays cheap relative to the full
    tool-calling loop above.
    """
    llm = ChatOllama(model=MODEL, base_url=OLLAMA_URL, temperature=0, num_predict=300)
    response = llm.invoke([
        SystemMessage(content=REPAIR_PROMPT),
        HumanMessage(content=f"Question: {question}\n\nDraft answer: {draft}"),
    ])
    return response.content.strip() or draft


def _try_deterministic_answer(question):
    """Mirror agent/__init__.py's Smart Search shortcut: for a simple
    factual lookup, answer directly from retrieved text with no LLM call at
    all, using agent/response.py's real filters (query-echo rejection,
    compound-heading rejection, the term-coverage tiebreak) instead of
    trusting the model to pick the right line out of a tool result. Returns
    None for anything that isn't a clean single-fact match - the caller
    falls through to the full agent loop for those.

    Bug found 2026-11-24: without a gate here, this ran for every question,
    including ones with nothing to do with the report ("what is the weather
    in islamabad?") - it would search the PDF anyway, find some unrelated
    short clean-looking line, and confidently return it as the answer,
    never reaching the weather tool at all. agent/planning.py's
    _wants_well_document() is the real gate your production agent uses to
    decide whether a question is even about the report before routing it;
    reused directly here for the same reason, not reimplemented.
    """
    if not _wants_well_document(question):
        return None
    tool_output = _search_knowledge_tool.invoke({"query": question})
    # _format_simple_lookup_answer expects the same {"tool", "status",
    # "results"} record shape agent/__init__.py builds from its own
    # execution loop - constructed here by hand since nothing in
    # langchain_variant runs that loop.
    results = [{"tool": "search_knowledge", "status": "completed", "results": [tool_output]}]
    return _format_simple_lookup_answer(question, results)


def run_langchain_agent(messages):
    """Run the LangChain agent over a conversation and return the answer text.

    messages: the same list[{"role", "content"}] shape run_agent() in
    agent/__init__.py takes. Unlike the old AgentExecutor version, LangGraph
    tracks one flat message list rather than a separate input/chat_history
    split, so the whole conversation (including the latest user turn) is
    converted and handed over as-is.
    """
    if not isinstance(messages, list) or not messages or messages[-1].get("role") != "user":
        raise ValueError("The last message must be from the user.")
    question = messages[-1]["content"]
    deterministic = _try_deterministic_answer(question)
    if deterministic is not None:
        return deterministic
    agent = _build_agent()
    result = agent.invoke({"messages": _to_langchain_messages(messages)})
    draft = result["messages"][-1].content
    return _repair_answer(question, draft)
