// In-app view of the LangGraph engine: the real nodes and edges from the server,
// with the route the last question took highlighted. Loaded after app.js (uses makeEl).
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const overlay = makeEl("div", "modal-overlay schematic-overlay");
  overlay.hidden = true;
  document.body.append(overlay);
  const close = () => { overlay.hidden = true; overlay.replaceChildren(); };
  overlay.addEventListener("click", (event) => { if (event.target === overlay) close(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !overlay.hidden) close(); });
  const svgEl = (tag, attrs, parent) => {
    const el = document.createElementNS(NS, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => el.setAttribute(k, v));
    if (parent) parent.append(el);
    return el;
  };
  // Where each node sits; the nodes and edges themselves come from the server.
  const AT = {
    __start__: [50, 120], route: [160, 120], tools: [300, 60], vision: [440, 60],
    structured: [600, 20], answer: [600, 75], extraction: [600, 130], chat: [300, 210], __end__: [730, 120],
  };
  const NOTE = {
    route: "Chooses which tool calls the question needs",
    tools: "LangChain tools: search, tables, weather, calculator",
    vision: "Reads scanned pages with the vision model",
    structured: "Exact table answer computed in code",
    answer: "Model writes the answer from the evidence",
    extraction: "Exports the report data as JSON",
    chat: "No report tool needed: plain model reply",
  };

  async function open(path) {
    overlay.replaceChildren();
    const card = makeEl("div", "modal schematic-card");
    const head = makeEl("div", "modal-header");
    head.append(makeEl("h2", "", "LangGraph - how this question ran"));
    const closer = makeEl("button", "icon-button", "x");
    closer.type = "button";
    closer.setAttribute("aria-label", "Close");
    closer.addEventListener("click", close);
    head.append(closer);
    card.append(head);
    overlay.append(card);
    overlay.hidden = false;
    const body = makeEl("p", "tools-intro", "Loading...");
    card.append(body);
    try {
      const response = await fetch("/api/langgraph");
      if (!response.ok) throw new Error("Could not load the graph.");
      const graph = await response.json();
      body.remove();
      const used = new Set(path || []);
      used.add("__start__"); used.add("__end__");
      const steps = ["__start__", ...(path || []), "__end__"];
      const taken = new Set(steps.slice(1).map((node, i) => `${steps[i]}>${node}`));
      const svg = svgEl("svg", { viewBox: "0 0 800 260", class: "graph-svg", role: "img", "aria-label": "LangGraph nodes and edges" });
      const defs = svgEl("defs", {}, svg);
      const marker = svgEl("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 9, markerHeight: 9, markerUnits: "userSpaceOnUse", orient: "auto" }, defs);
      svgEl("path", { d: "M0 0 10 5 0 10z", fill: "context-stroke" }, marker);
      graph.edges.forEach((edge) => {
        const a = AT[edge.from], b = AT[edge.to];
        if (!a || !b) return;
        const hot = taken.has(`${edge.from}>${edge.to}`);
        svgEl("path", {
          d: `M${a[0] + 42} ${a[1]} C${(a[0] + b[0]) / 2 + 40} ${a[1]} ${(a[0] + b[0]) / 2 - 40} ${b[1]} ${b[0] - 42} ${b[1]}`,
          class: `graph-edge${hot ? " hot" : ""}${edge.conditional ? " cond" : ""}`, "marker-end": "url(#arrow)",
        }, svg);
      });
      Object.keys(AT).forEach((id) => {
        if (!graph.nodes.includes(id)) return;
        const [x, y] = AT[id], edge = id.startsWith("__");
        const group = svgEl("g", { class: `graph-box${used.has(id) ? " hot" : ""}${edge ? " term" : ""}` }, svg);
        svgEl("rect", { x: x - 42, y: y - 15, width: 84, height: 30, rx: edge ? 15 : 8 }, group);
        const label = svgEl("text", { x, y: y + 4, "text-anchor": "middle" }, group);
        label.textContent = edge ? (id === "__start__" ? "start" : "end") : id;
        if (NOTE[id]) svgEl("title", {}, group).textContent = NOTE[id];
      });
      card.append(svg);
      const list = makeEl("div", "graph-notes");
      (path || []).forEach((node) => { if (NOTE[node]) list.append(makeEl("p", "tool-note", `${node}: ${NOTE[node]}`)); });
      card.append(makeEl("p", "tools-intro", "Lit nodes are the ones this question went through. Dashed lines are the choices the graph makes."), list);
    } catch (error) {
      body.className = "tool-error";
      body.textContent = error.message;
    }
  }
  window.openGraphView = open;
})();
