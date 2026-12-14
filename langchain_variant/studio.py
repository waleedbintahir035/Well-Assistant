"""Entry point for LangGraph Studio: `langgraph dev` loads `graph` from here (see langgraph.json)."""
import llm_gemini
from langchain_variant.pure import Used, build_graph

graph = build_graph(llm_gemini.enabled(), Used(), None)
