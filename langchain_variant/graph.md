# LangGraph engine

Regenerate with `graph.get_graph().draw_mermaid()`; paste into https://mermaid.live or any Mermaid viewer.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	route(route)
	tools(tools<hr/><small><em>__tools = calculate, get_weather, search_well_data, search_knowledge, extract_well_data</em></small>)
	vision(vision)
	structured(structured)
	extraction(extraction)
	answer(answer)
	chat(chat)
	__end__([<p>__end__</p>]):::last
	__start__ --> route;
	route -.-> chat;
	route -.-> tools;
	tools --> vision;
	vision -.-> answer;
	vision -.-> extraction;
	vision -.-> structured;
	answer --> __end__;
	chat --> __end__;
	extraction --> __end__;
	structured --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

Studio: `pip install "langgraph-cli[inmem]"` then `langgraph dev` from the project folder.
