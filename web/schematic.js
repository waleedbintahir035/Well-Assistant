// Well schematic: draws a report's casing, perforations, plugs and cuts from its extracted tables.
// Loaded after app.js (uses makeEl and selectedDocument). Click any item to see its values and open its page.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  // TOP is ground level (depth 0). The space above it holds the illustrative wellhead and tree.
  const W = 860, H = 890, TOP = 170, BOTTOM = 860, CX = 340, AXIS = 70;
  const overlay = makeEl("div", "modal-overlay schematic-overlay");
  overlay.hidden = true;
  document.body.append(overlay);

  const svgEl = (tag, attrs, parent) => {
    const el = document.createElementNS(NS, tag);
    Object.entries(attrs || {}).forEach(([key, value]) => el.setAttribute(key, value));
    if (parent) parent.append(el);
    return el;
  };
  const feet = (value) => `${Math.round(value).toLocaleString()} ft`;

  function close() { overlay.hidden = true; overlay.replaceChildren(); }
  overlay.addEventListener("click", (event) => { if (event.target === overlay) close(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !overlay.hidden) close(); });

  function niceStep(max) {
    const rough = max / 8, power = 10 ** Math.floor(Math.log10(rough));
    return [1, 2, 5, 10].map((m) => m * power).find((step) => step >= rough);
  }

  // An original, generic wellhead and Christmas tree drawn above ground level: cap, swab valve, two wing
  // valves, master valve, flange, tubing head with hangers, and casing head with side outlets. It is a
  // symbol only (not taken from the report), so it is labelled "illustrative" and opens a note when clicked.
  function drawTree(svg, groundY, onSelect) {
    const top = groundY - 152;
    const g = svgEl("g", { class: "sc-tree sc-fade", tabindex: 0, role: "button", "aria-label": "Wellhead and tree (illustrative)" }, svg);
    const line = (x1, y1, x2, y2) => svgEl("line", { x1: CX + x1, y1: top + y1, x2: CX + x2, y2: top + y2, class: "sc-tl" }, g);
    const box = (x, y, w, h) => svgEl("rect", { x: CX + x, y: top + y, width: w, height: h, class: "sc-tl" }, g);
    const valve = (x, y, r) => {   // hand-wheel valve symbol: circle with a cross
      svgEl("circle", { cx: CX + x, cy: top + y, r, class: "sc-tl" }, g);
      const d = r * 0.7;
      line(x - d, y - d, x + d, y + d);
      line(x - d, y + d, x + d, y - d);
    };
    box(-14, 0, 28, 9);                       // cap
    line(-8, 9, -8, 22); line(8, 9, 8, 22);   // neck
    box(-18, 22, 36, 24); valve(0, 34, 8);    // swab valve
    box(-14, 46, 28, 30);                     // tee body
    box(-104, 50, 90, 12); box(14, 50, 90, 12);           // wing pipes
    valve(-58, 56, 8); valve(58, 56, 8);                  // wing valves
    box(-110, 46, 6, 20); box(104, 46, 6, 20);            // wing flanges
    box(-18, 76, 36, 24); valve(0, 88, 8);    // master valve
    box(-30, 100, 60, 8);                     // flange
    box(-26, 102, 6, 4); box(20, 102, 6, 4);  // bolts
    svgEl("polygon", {
      points: [[-24, 108], [24, 108], [38, 134], [-38, 134]].map(([x, y]) => `${CX + x},${top + y}`).join(" "),
      class: "sc-tl",
    }, g);                                    // tubing head spool
    box(-16, 114, 32, 5); box(-16, 122, 32, 5);           // hangers
    line(-8, 100, -8, 152); line(8, 100, 8, 152);         // bore
    box(-46, 134, 92, 18);                    // casing head
    [137, 147].forEach((dy) => {              // side outlets with small valves
      line(46, dy, 56, dy); valve(60, dy, 4); line(64, dy, 74, dy);
    });
    const label = svgEl("text", { x: CX - 52, y: top + 92, class: "sc-label", "text-anchor": "end" }, g);
    label.textContent = "Illustrative wellhead";
    g.addEventListener("click", () => onSelect(g));
    g.addEventListener("keydown", (event) => { if (event.key === "Enter") onSelect(g); });
    return g;
  }

  function draw(data, details, hit) {
    const scale = (BOTTOM - TOP) / data.max_depth;
    const y = (depth) => TOP + depth * scale;
    let step_ = 0; // build order: each item appears a moment after the one before
    const nextDelay = () => `${(step_++ * 0.13).toFixed(2)}s`;
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "schematic-svg", role: "img", "aria-label": "Well schematic" });
    const select = (item, kind, node) => {
      svg.querySelectorAll(".sc-selected").forEach((el) => el.classList.remove("sc-selected"));
      node.classList.add("sc-selected");
      showDetails(details, data, item, kind);
    };
    const shape = (item, kind, attrs, className) => {
      const node = svgEl("rect", { ...attrs, class: `sc-shape sc-grow ${className}${item.flags.length ? " sc-flagged" : ""}`, tabindex: 0 }, svg);
      node.style.animationDelay = nextDelay();
      if (hit && hit(item, kind)) node.classList.add("sc-glow");
      node.append(Object.assign(svgEl("title"), { textContent: `${item.label}: ${feet(item.top)} to ${feet(item.base)}` }));
      node.addEventListener("click", () => select(item, kind, node));
      node.addEventListener("keydown", (event) => { if (event.key === "Enter") select(item, kind, node); });
      return node;
    };

    // depth axis
    const step = niceStep(data.max_depth);
    svgEl("line", { x1: AXIS, x2: AXIS, y1: TOP, y2: BOTTOM, class: "sc-axis" }, svg);
    for (let depth = 0; depth <= data.max_depth; depth += step) {
      svgEl("line", { x1: AXIS - 5, x2: AXIS, y1: y(depth), y2: y(depth), class: "sc-axis" }, svg);
      svgEl("text", { x: AXIS - 9, y: y(depth) + 4, class: "sc-tick", "text-anchor": "end" }, svg).textContent = depth.toLocaleString();
    }
    svgEl("text", { x: 14, y: TOP - 14, class: "sc-tick" }, svg).textContent = "Depth (MD, ft)";

    // ground level and the illustrative wellhead above it
    svgEl("line", { x1: AXIS, x2: W - 30, y1: TOP, y2: TOP, class: "sc-ground" }, svg);
    svgEl("text", { x: W - 34, y: TOP - 6, class: "sc-tick", "text-anchor": "end" }, svg).textContent = "Ground level";
    drawTree(svg, TOP, (node) => {
      svg.querySelectorAll(".sc-selected").forEach((el) => el.classList.remove("sc-selected"));
      node.classList.add("sc-selected");
      showTree(details, data);
    });

    // casing strings, widest first so narrower ones sit inside
    const half = (item) => 8 + (item.size || 6) * 4;
    const WALL = 4;
    const casings = [...data.casings].sort((a, b) => (b.size || 0) - (a.size || 0));
    const widest = casings.length ? half(casings[0]) : 40;
    // hatched cement and crosshatched plug patterns
    const defs = svgEl("defs", {}, svg);
    const hatch = svgEl("pattern", { id: "sc-hatch", width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
        svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 6, stroke: "#c9b79c", "stroke-width": 1.4 }, hatch);
    const cross = svgEl("pattern", { id: "sc-cross", width: 8, height: 8, patternUnits: "userSpaceOnUse" }, defs);
        svgEl("path", { d: "M0 0L8 8M8 0L0 8", stroke: "#8f9488", "stroke-width": 1 }, cross);
    // each string is a hollow pipe: steel wall band around a dark bore. Widest first so narrower strings sit inside.
    casings.forEach((item, i) => {
      const w = half(item), top = y(item.top), height = Math.max(3, y(item.base) - top);
      if (item.toc != null && item.toc < item.base) {      // cement outside the pipe, from top of cement to the shoe
        const gap = i ? half(casings[i - 1]) - w : 12;
        const cw = Math.max(3, Math.min(8, gap - 1)), cTop = y(Math.max(item.toc, item.top));
        [CX - w - cw, CX + w].forEach((x) =>
          svgEl("rect", { x, y: cTop, width: cw, height: Math.max(2, y(item.base) - cTop), class: "sc-cementfill" }, svg));
      }
      const node = shape(item, "Casing", { x: CX - w, y: top, width: 2 * w, height }, "sc-casing");
      if (height > 2 * WALL) svgEl("rect", { x: CX - w + WALL, y: top, width: 2 * (w - WALL), height: height - WALL, class: "sc-bore" }, svg);
      void node;
    });
    // shoe: a heavy bar across each string's bottom with the pipe size written on it
    casings.forEach((item) => {
      const w = half(item), base = y(item.base);
      svgEl("line", { x1: CX - w, x2: CX + w, y1: base, y2: base, class: "sc-shoe sc-fade" }, svg);
      if (item.size) svgEl("text", { x: CX, y: base - 6, class: "sc-size sc-fade", "text-anchor": "middle" }, svg).textContent = `${item.size}"`;
    });
    // plugs fill the bore of the narrowest string around them
    data.plugs.forEach((item) => {
      const mid = (item.top + item.base) / 2;
      const around = casings.filter((c) => c.top <= mid && c.base >= mid).map(half);
      const bore = around.length ? Math.min(...around) - WALL - 2 : 16;
      const node = shape(item, item.kind, { x: CX - bore, y: y(item.top), width: 2 * bore, height: Math.max(4, y(item.base) - y(item.top)) },
        item.kind === "Cement Plug" ? "sc-cement" : "sc-plug");
      node.style.fill = item.kind === "Cement Plug" ? "url(#sc-hatch)" : "url(#sc-cross)";
    });
    // tubing string (thin double-walled pipe) and packers (rubber elements sealing tubing to casing); only if the report has them
    const boreAt = (depth) => {
      const around = casings.filter((c) => c.top <= depth && c.base >= depth).map(half);
      return (around.length ? Math.min(...around) : 30) - WALL;
    };
    (data.tubing || []).forEach((item) => {
      const t = Math.max(5, Math.min((item.size || 3.5) * 2.2, boreAt((item.top + item.base) / 2) - 10));
      const node = shape(item, "Tubing", { x: CX - t, y: y(item.top), width: 2 * t, height: Math.max(3, y(item.base) - y(item.top)) }, "sc-tubing");
      void node;
      svgEl("rect", { x: CX - t + 2, y: y(item.top), width: 2 * (t - 2), height: Math.max(2, y(item.base) - y(item.top)), class: "sc-bore" }, svg);
      const label = svgEl("text", { x: CX, y: y(item.base) + 13, class: "sc-label sc-fade", "text-anchor": "middle" }, svg);
      label.textContent = `Tbg ${item.size ? item.size + '"' : ""}`.trim();
    });
    (data.packers || []).forEach((item) => {
      const bore = boreAt(item.top), tube = data.tubing && data.tubing.length ? 8 : 4;
      [[CX - bore, bore - tube], [CX + tube, bore - tube]].forEach(([x, width]) => {
        const node = shape(item, "Packer", { x, y: y(item.top) - 5, width: Math.max(3, width), height: 10 }, "sc-packer");
        void node;
      });
    });
    // perforations: left lane; cuts: right lane
    data.perforations.forEach((item) => {
      shape(item, "Perforation", { x: CX - widest - 30, y: y(item.top), width: 14, height: Math.max(5, y(item.base) - y(item.top)) }, "sc-perf");
    });
    data.cuts.forEach((item) => {
      shape(item, item.kind, { x: CX + widest + 16, y: y(item.top), width: 12, height: Math.max(4, y(item.base) - y(item.top)) },
        item.kind === "Casing Punch" ? "sc-punch" : "sc-mill");
    });
    // left labels as on engineering schematics: shoe depth and top of cement
    let lastLeft = -99;
    [...data.casings].sort((a, b) => a.base - b.base).forEach((item) => {
      const labelY = Math.max(y(item.base), lastLeft + 15);
      lastLeft = labelY;
      const t = svgEl("text", { x: CX - widest - 36, y: labelY + 4, class: "sc-label sc-fade", "text-anchor": "end" }, svg);
      t.textContent = `MD ${Math.round(item.base).toLocaleString()}.0 ft${item.toc != null ? `, TOC ${Math.round(item.toc).toLocaleString()}.0 ft` : ""}`;
    });
    // shoe labels for casing, spaced so they do not overlap
    let last = -99;
    [...data.casings].sort((a, b) => a.base - b.base).forEach((item) => {
      const labelY = Math.max(y(item.base), last + 15);
      last = labelY;
      const w = half(item);
      const delay = nextDelay();
      const leader = svgEl("line", { x1: CX + w, x2: CX + widest + 50, y1: y(item.base), y2: labelY, class: "sc-leader sc-fade" }, svg);
      leader.style.animationDelay = delay;
      const text = svgEl("text", { x: CX + widest + 54, y: labelY + 4, class: "sc-label sc-fade" }, svg);
      text.style.animationDelay = delay;
      text.textContent =
        `${item.size ? item.size + '" ' : ""}${item.label.replace(/ Casing$/, "")} shoe ${Math.round(item.base).toLocaleString()}`;
    });
    if (hit && svg.querySelector(".sc-glow")) svg.classList.add("sc-focus");
    return svg;
  }

  // Which drawn items does an answer talk about? Those whose depths it quotes, else those of the kind it names.
  function matcher(text) {
    const depths = new Set((String(text).match(/\d[\d,]*(?:\.\d+)?/g) || []).map((n) => Math.round(parseFloat(n.replace(/,/g, "")))));
    const lower = String(text).toLowerCase();
    const named = [["perforation", /perforat/], ["plug", /plug/], ["casing", /casing|shoe|liner/], ["cut", /punch|mill/]]
      .filter(([, re]) => re.test(lower)).map(([key]) => key);
    const group = (kind) => (/perf/i.test(kind) ? "perforation" : /plug/i.test(kind) ? "plug" : /punch|mill/i.test(kind) ? "cut" : "casing");
    const byDepth = (item) => depths.has(Math.round(item.top)) || depths.has(Math.round(item.base));
    return { any: named.length > 0, hit: (item, kind) => byDepth(item) || (named.includes(group(kind)) && !depths.size) };
  }

  function showTree(box, data) {
    box.replaceChildren(makeEl("b", "", "Wellhead and tree"));
    box.append(makeEl("p", "tool-note", "Illustrative symbol. It is drawn generically and is not taken from the report."));
    if (data.wellhead) {
      box.append(makeEl("p", "tool-note", `Report wellhead: ${data.wellhead.type || "not named"}${data.wellhead.slots ? `, ${data.wellhead.slots} slots` : ""}`));
      const link = makeEl("a", "primary-button schematic-link", `Open page ${data.wellhead.page}`);
      link.href = `/reports/${encodeURIComponent(data.document)}#page=${data.wellhead.page}`;
      link.target = "_blank";
      link.rel = "noopener";
      box.append(link);
    }
  }

  function showDetails(box, data, item, kind) {
    box.replaceChildren(makeEl("b", "", `${kind}: ${item.label}`));
    const lines = [`Top ${feet(item.top)}, base ${feet(item.base)} (${feet(item.base - item.top)} long)`];
    if (item.size) lines.push(`Pipe size ${item.size}"${item.hole ? `, hole ${item.hole}"` : ""}`);
    if (item.toc) lines.push(`Top of cement ${feet(item.toc)}`);
    lines.forEach((text) => box.append(makeEl("p", "tool-note", text)));
    item.flags.forEach((text) => box.append(makeEl("p", "tool-error", text)));
    const link = makeEl("a", "primary-button schematic-link", `Open page ${item.page}`);
    link.href = `/reports/${encodeURIComponent(data.document)}#page=${item.page}`;
    link.target = "_blank";
    link.rel = "noopener";
    box.append(link);
  }

  const LEGEND = [["sc-casing", "Casing"], ["sc-perf", "Perforation"], ["sc-plug", "Solid plug"], ["sc-cement", "Cement plug"],
    ["sc-mill", "Section mill"], ["sc-punch", "Casing punch"], ["sc-tubing", "Tubing"], ["sc-packer", "Packer"]];

  async function open(filename, answer) {
    const hit = answer ? matcher(answer).hit : null;
    overlay.replaceChildren();
    const card = makeEl("div", "modal schematic-card");
    const head = makeEl("div", "modal-header");
    head.append(makeEl("h2", "", `Well schematic - ${filename}`));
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
      const response = await fetch(`/api/documents/${encodeURIComponent(filename)}/schematic`);
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Could not load the schematic.");
      const data = await response.json();
      if (data.empty) {
        body.textContent = "This report has no casing, perforation or plug tables with depths, so there is nothing to draw.";
        return;
      }
      body.remove();
      const layout = makeEl("div", "schematic-layout");
      const details = makeEl("div", "schematic-details");
      details.append(makeEl("p", "tool-note", "Click a casing string, perforation, plug or cut to see its values and open its page."));
      const legend = makeEl("div", "schematic-legend");
      LEGEND.forEach(([cls, text]) => {
        const row = makeEl("span", "schematic-key");
        row.append(Object.assign(makeEl("i", `sc-swatch ${cls}`), {}), document.createTextNode(text));
        legend.append(row);
      });
      const side = makeEl("div", "schematic-side");
      const replay = makeEl("button", "secondary-button", "Replay build");
      replay.type = "button";
      replay.addEventListener("click", () => layout.firstChild.replaceWith(draw(data, details, hit)));
      side.append(details, legend, replay);
      if (data.wellhead) side.append(makeEl("p", "tool-note", `Wellhead: ${data.wellhead.type || "not named"}${data.wellhead.slots ? `, ${data.wellhead.slots} slots` : ""} (page ${data.wellhead.page})`));
      data.warnings.forEach((text) => side.append(makeEl("p", "tool-note", text)));
      layout.append(draw(data, details, hit), side);
      card.append(layout);
    } catch (error) {
      body.className = "tool-error";
      body.textContent = error.message;
    }
  }

  const button = makeEl("button", "icon-button schematic-button", "Schematic");
  button.type = "button";
  button.title = "Draw this report's well schematic (or a log's chart)";
  button.addEventListener("click", () => {
    if (!selectedDocument) return;
    if (/\.las$/i.test(selectedDocument) && window.openWellLog) window.openWellLog(selectedDocument);
    else open(selectedDocument);
  });
  const clear = document.querySelector("#clear-chat");
  clear.before(button);
  window.openWellSchematic = open;

  // Under an answer about perforations, plugs, casing or cuts: a button that opens the picture with those lit up.
  const realRender = window.renderAnswerBody;
  window.renderAnswerBody = function (body, text) {
    realRender(body, text);
    if (selectedDocument && matcher(text).any) {
      const filename = selectedDocument;
      // Only offer the button when this report has something to draw (Talisman has no casing/plug tables).
      hasSchematic(filename).then((drawable) => {
        if (!drawable || !body.isConnected) return;
        const show = makeEl("button", "secondary-button schematic-ask", "Show on schematic");
        show.type = "button";
        show.addEventListener("click", () => open(filename, text));
        body.append(document.createElement("br"), show);
      });
    }
  };

  const drawableByReport = new Map();
  function hasSchematic(filename) {
    if (!drawableByReport.has(filename)) {
      drawableByReport.set(filename, fetch(`/api/documents/${encodeURIComponent(filename)}/schematic`)
        .then((response) => (response.ok ? response.json() : null))
        .then((data) => Boolean(data && !data.empty))
        .catch(() => false));
    }
    return drawableByReport.get(filename);
  }

  // "show me the well", "draw the schematic" and similar open the picture instead of going to the model.
  const ASKS_FOR_SCHEMATIC = /^\s*(?:(?:please\s+)?(?:show|draw|display|open|see|give|build)\b.*\b(?:well|wellbore|schematic|diagram)\b.*|(?:well\s+)?schematic\s*\??)\s*$/i;
  const realSend = window.sendMessage;
  window.sendMessage = function (text) {
    if (selectedDocument && ASKS_FOR_SCHEMATIC.test(String(text))) {
      const box = document.querySelector("#prompt");
      if (box) { box.value = ""; box.style.height = "auto"; }
      open(selectedDocument);
      return Promise.resolve();
    }
    return realSend(text);
  };
})();
