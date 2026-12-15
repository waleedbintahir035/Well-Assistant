// Well log chart: draws an uploaded LAS file as side-by-side curve tracks with depth running down.
// Loaded after app.js (uses makeEl). Hover to read every curve at a depth; answers about a log get a button.
// The Files/Logs toggle and the log cards live in app.js; this file draws the chart.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const overlay = makeEl("div", "modal-overlay schematic-overlay");
  overlay.hidden = true;
  document.body.append(overlay);

  const svgEl = (tag, attrs, parent) => {
    const el = document.createElementNS(NS, tag);
    Object.entries(attrs || {}).forEach(([key, value]) => el.setAttribute(key, value));
    if (parent) parent.append(el);
    return el;
  };
  const COLORS = ["#d9534f", "#2f7fd1", "#2e9e5b", "#b8860b", "#8e5bd1", "#d1762f"];
  const number = (value) => (value === null || value === undefined ? "-" : Math.abs(value) >= 1000 ? Math.round(value).toLocaleString() : String(Math.round(value * 100) / 100));
  let knownLogs = [];


  // ---- Export: PNG and SVG of the chart as currently shown, CSV of the samples ----
  const FILE_SAFE = (text) => String(text).replace(/[^\w.-]+/g, "_").replace(/^_+|_+$/g, "") || "well_log";
  function download(blob, filename) {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 4000);
  }
  // A standalone copy of the chart: styles written onto the shapes, white page, title above the tracks.
  function exportableSvg(svg, title, subtitle) {
    const copy = svg.cloneNode(true);
    copy.querySelectorAll(".log-cursor").forEach((el) => el.remove());
    const styles = {
      "log-track": { fill: "none", stroke: "#b5b5b5" },
      "log-grid": { stroke: "#d8d8d8", "stroke-width": "0.5" },
      "log-band": { fill: "#f0b429", "fill-opacity": "0.28" },
      "sc-tick": { fill: "#555555", "font-size": "12" },
      "sc-label": { "font-size": "12", "font-weight": "600" },
    };
    copy.querySelectorAll("*").forEach((el) => {
      (el.getAttribute("class") || "").split(/\s+/).forEach((name) => {
        Object.entries(styles[name] || {}).forEach(([key, value]) => { if (!el.hasAttribute(key)) el.setAttribute(key, value); });
      });
      if (el.classList.contains("sc-label") && !el.hasAttribute("fill")) el.setAttribute("fill", "#222222");
      el.removeAttribute("class");
    });
    const box = svg.viewBox.baseVal, shift = 46;
    const body = document.createElementNS(NS, "g");
    body.setAttribute("transform", `translate(0 ${shift})`);
    while (copy.firstChild) body.append(copy.firstChild);
    const page = document.createElementNS(NS, "rect");
    page.setAttribute("width", box.width); page.setAttribute("height", box.height + shift); page.setAttribute("fill", "#ffffff");
    const head = document.createElementNS(NS, "text");
    head.setAttribute("x", 8); head.setAttribute("y", 20); head.setAttribute("font-size", "16"); head.setAttribute("font-weight", "600"); head.setAttribute("fill", "#111111");
    head.textContent = title;
    const sub = document.createElementNS(NS, "text");
    sub.setAttribute("x", 8); sub.setAttribute("y", 38); sub.setAttribute("font-size", "12"); sub.setAttribute("fill", "#555555");
    sub.textContent = subtitle;
    copy.append(page, head, sub, body);
    copy.setAttribute("xmlns", NS);
    copy.setAttribute("viewBox", `0 0 ${box.width} ${box.height + shift}`);
    copy.setAttribute("width", box.width); copy.setAttribute("height", box.height + shift);
    copy.setAttribute("font-family", "Arial, Helvetica, sans-serif");
    copy.removeAttribute("role"); copy.removeAttribute("style"); copy.removeAttribute("class");
    return copy;
  }
  const svgText = (svg) => `<?xml version="1.0" encoding="UTF-8"?>\n${new XMLSerializer().serializeToString(svg)}`;
  function exportSvg(svg, title, subtitle, filename) {
    download(new Blob([svgText(exportableSvg(svg, title, subtitle))], { type: "image/svg+xml" }), `${filename}.svg`);
  }
  function exportPng(svg, title, subtitle, filename) {
    const copy = exportableSvg(svg, title, subtitle);
    const width = Number(copy.getAttribute("width")), height = Number(copy.getAttribute("height")), scale = 2;
    const image = new Image();
    image.onload = () => {
      const canvas = document.createElement("canvas");
      canvas.width = width * scale; canvas.height = height * scale;
      const context = canvas.getContext("2d");
      context.fillStyle = "#ffffff"; context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => blob && download(blob, `${filename}.png`), "image/png");
    };
    image.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svgText(copy));
  }

  function close() { overlay.hidden = true; overlay.replaceChildren(); }
  overlay.addEventListener("click", (event) => { if (event.target === overlay) close(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !overlay.hidden) close(); });

  async function refreshList() {
    try {
      const response = await fetch("/api/logs");
      knownLogs = response.ok ? (await response.json()).logs : [];
    } catch (error) {
      knownLogs = [];
    }
    return knownLogs;
  }

  const isResistivity = (curve) => /^(res|ild|lld|rt|ilm|lls|rxo)/i.test(curve.mnemonic) || /resistiv/i.test(curve.description);

  // One track per curve. Resistivity uses a log scale when it spans more than two decades, as in a normal log display.
  function draw(data, details, highlight, view) {
    const curves = data.curves.filter((curve) => curve.min !== null);
    const depths = data.depth;
    const unit = data.summary.depth_unit;
    const trackW = 150, gap = 14, left = 64, top = 56, height = 760;
    const width = left + curves.length * (trackW + gap) + 12;
    const d0 = view.v0, d1 = view.v1;
    const y = (depth) => top + ((depth - d0) / (d1 - d0 || 1)) * height;
    const svg = svgEl("svg", { viewBox: `0 0 ${width} ${top + height + 24}`, class: "schematic-svg log-svg", role: "img", "aria-label": `Log chart of ${data.summary.name}` });

    // depth axis
    const step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000].find((s) => (d1 - d0) / s <= 12) || 1000;
    for (let depth = Math.ceil(d0 / step) * step; depth <= d1; depth += step) {
      svgEl("line", { x1: left - 6, x2: width - 8, y1: y(depth), y2: y(depth), class: "log-grid" }, svg);
      const label = svgEl("text", { x: left - 10, y: y(depth) + 4, "text-anchor": "end", class: "sc-tick" }, svg);
      label.textContent = depth.toLocaleString();
    }
    const axisTitle = svgEl("text", { x: 8, y: top - 14, class: "sc-label" }, svg);
    axisTitle.textContent = `Depth (${unit})`;

    if (highlight) {
      const a = Math.max(d0, Math.min(highlight.top, highlight.base)), b = Math.min(d1, Math.max(highlight.top, highlight.base));
      svgEl("rect", { x: left - 6, y: y(a) - (a === b ? 1.5 : 0), width: width - left - 2, height: Math.max(3, y(b) - y(a)), class: "log-band" }, svg);
    }

    const scales = curves.map((curve, index) => {
      const x0 = left + index * (trackW + gap);
      const useLog = isResistivity(curve) && curve.min > 0 && curve.max / curve.min > 100;
      const lo = useLog ? Math.log10(curve.min) : curve.min, hi = useLog ? Math.log10(curve.max) : curve.max;
      const x = (value) => x0 + ((useLog ? Math.log10(value) : value) - lo) / ((hi - lo) || 1) * trackW;
      const color = COLORS[index % COLORS.length];
      svgEl("rect", { x: x0, y: top, width: trackW, height, class: "log-track" }, svg);
      const title = svgEl("text", { x: x0 + trackW / 2, y: top - 26, "text-anchor": "middle", class: "sc-label", fill: color }, svg);
      title.textContent = `${curve.mnemonic} (${curve.unit || "-"})`;
      const range = svgEl("text", { x: x0 + trackW / 2, y: top - 10, "text-anchor": "middle", class: "sc-tick" }, svg);
      range.textContent = `${number(curve.min)} - ${number(curve.max)}${useLog ? " (log)" : ""}`;
      // break the line where values are missing instead of joining across the gap
      let path = "", pen = false;
      depths.forEach((depth, i) => {
        const value = curve.values[i];
        if (depth < d0 - (d1 - d0) * 0.02 || depth > d1 + (d1 - d0) * 0.02) { pen = false; return; }
        if (value === null || (useLog && value <= 0)) { pen = false; return; }
        path += `${pen ? "L" : "M"}${x(value).toFixed(1)} ${y(depth).toFixed(1)} `;
        pen = true;
      });
      svgEl("path", { d: path, fill: "none", stroke: color, "stroke-width": 1.4, class: "log-line" }, svg);
      return { x0, x, color, curve };
    });

    // hover read-out
    const cursor = svgEl("line", { x1: left - 6, x2: width - 8, y1: 0, y2: 0, class: "log-cursor", visibility: "hidden" }, svg);
    const readout = (depth, index) => {
      details.replaceChildren(makeEl("p", "tool-note", `Depth ${number(depth)} ${unit}`));
      curves.forEach((curve, k) => {
        const row = makeEl("p", "tool-note", `${curve.mnemonic}: ${number(curve.values[index])} ${curve.unit || ""}`);
        row.style.color = COLORS[k % COLORS.length];
        details.append(row);
      });
    };
    svg.addEventListener("mousemove", (event) => {
      const box = svg.getBoundingClientRect();
      const scale = svg.viewBox.baseVal.height / box.height;
      const py = (event.clientY - box.top) * scale;
      if (py < top || py > top + height) { cursor.setAttribute("visibility", "hidden"); return; }
      const depth = d0 + ((py - top) / height) * (d1 - d0);
      let best = 0;
      depths.forEach((value, i) => { if (value >= d0 && value <= d1 && Math.abs(value - depth) < Math.abs(depths[best] - depth)) best = i; });
      cursor.setAttribute("y1", y(depths[best])); cursor.setAttribute("y2", y(depths[best]));
      cursor.setAttribute("visibility", "visible");
      readout(depths[best], best);
    });
    return svg;
  }

  async function show(name, highlight) {
    overlay.replaceChildren();
    const card = makeEl("div", "modal schematic-card");
    const head = makeEl("div", "modal-header");
    head.append(makeEl("h2", "", `Well log - ${name}`));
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
      const response = await fetch(`/api/logs/${encodeURIComponent(name)}`);
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Could not load the log.");
      const data = await response.json();
      body.remove();
      const info = data.summary;
      card.append(makeEl("p", "tools-intro",
        `${info.well || "Unnamed well"}${info.company ? ` - ${info.company}` : ""}${info.county ? `, ${info.county}` : ""}${info.state ? `, ${info.state}` : ""}. ` +
        `${number(info.start)} to ${number(info.stop)} ${info.depth_unit}, ${info.samples} samples.`));
      const layout = makeEl("div", "schematic-layout");
      const details = makeEl("div", "schematic-details");
      details.append(makeEl("p", "tool-note", "Move the pointer over the chart to read every curve at that depth."));
      const side = makeEl("div", "schematic-side");
      side.append(details);
      if (highlight) side.append(makeEl("p", "tool-note", `Highlighted: ${number(highlight.top)}${highlight.top === highlight.base ? "" : ` to ${number(highlight.base)}`} ${info.depth_unit}`));
      if (data.downsampled) side.append(makeEl("p", "tool-note", "Large log: every nth sample is drawn. Values in answers use every sample."));
      const full = { lo: Math.min(...data.depth), hi: Math.max(...data.depth) };
      const view = { v0: full.lo, v1: full.hi };
      const holder = makeEl("div", "log-holder");
      const render = () => holder.replaceChildren(draw(data, details, highlight, view));
      const zoom = (factor, centre) => {
        const span = view.v1 - view.v0, mid = centre === undefined ? (view.v0 + view.v1) / 2 : centre;
        const next = Math.min(full.hi - full.lo, Math.max((full.hi - full.lo) / 2000, span * factor));
        const ratio = (mid - view.v0) / (span || 1);
        view.v0 = mid - ratio * next; view.v1 = view.v0 + next;
        if (view.v0 < full.lo) { view.v1 += full.lo - view.v0; view.v0 = full.lo; }
        if (view.v1 > full.hi) { view.v0 -= view.v1 - full.hi; view.v1 = full.hi; }
        view.v0 = Math.max(full.lo, view.v0);
        render();
      };
      const bar = makeEl("div", "log-zoom");
      [["+", "Zoom in", () => zoom(0.5)], ["-", "Zoom out", () => zoom(2)], ["Reset", "Show the whole log", () => { view.v0 = full.lo; view.v1 = full.hi; render(); }]].forEach(([text, label, act]) => {
        const b = makeEl("button", "secondary-button", text); b.type = "button"; b.title = label; b.setAttribute("aria-label", label);
        b.addEventListener("click", act); bar.append(b);
      });
      const stem = () => FILE_SAFE(`${info.well || name}_${Math.round(view.v0)}-${Math.round(view.v1)}${info.depth_unit}`);
      const subtitle = () => `${name} - depth ${number(view.v0)} to ${number(view.v1)} ${info.depth_unit}` + (highlight ? ` - highlighted ${number(Math.min(highlight.top, highlight.base))} to ${number(Math.max(highlight.top, highlight.base))}` : "");
      const spacer = makeEl("span", "log-bar-gap"); bar.append(spacer);
      [["PNG", "Save the chart as an image", () => exportPng(holder.querySelector("svg"), `Well log - ${info.well || name}`, subtitle(), stem())],
       ["SVG", "Save the chart as a vector file", () => exportSvg(holder.querySelector("svg"), `Well log - ${info.well || name}`, subtitle(), stem())],
       ["CSV", "Save the curve values as a spreadsheet file (the depth range on screen)", () => {
         const zoomed = view.v0 > full.lo || view.v1 < full.hi;
         const url = `/api/logs/${encodeURIComponent(name)}/csv` + (zoomed ? `?top=${view.v0}&base=${view.v1}` : "");
         const link = document.createElement("a"); link.href = url; link.download = ""; document.body.append(link); link.click(); link.remove();
       }]].forEach(([text, title, act]) => {
        const b = makeEl("button", "secondary-button", text); b.type = "button"; b.title = title; b.setAttribute("aria-label", title);
        b.addEventListener("click", act); bar.append(b);
      });
      bar.append(makeEl("span", "tool-note", "Scroll over the chart to zoom, drag to move. Exports use the range on screen."));
      const depthAt = (event) => {
        const svg = holder.querySelector("svg"), box = svg.getBoundingClientRect();
        const vb = svg.viewBox.baseVal, py = (event.clientY - box.top) * (vb.height / box.height);
        return view.v0 + Math.min(1, Math.max(0, (py - 56) / 760)) * (view.v1 - view.v0);
      };
      holder.addEventListener("wheel", (event) => { event.preventDefault(); zoom(event.deltaY < 0 ? 0.8 : 1.25, depthAt(event)); }, { passive: false });
      let drag = null;
      holder.addEventListener("mousedown", (event) => { drag = { y: event.clientY, v0: view.v0, v1: view.v1 }; });
      window.addEventListener("mouseup", () => { drag = null; });
      holder.addEventListener("mousemove", (event) => {
        if (!drag || !(event.buttons & 1)) return;
        const svg = holder.querySelector("svg"), box = svg.getBoundingClientRect();
        const span = drag.v1 - drag.v0, shift = -((event.clientY - drag.y) / box.height) * (svg.viewBox.baseVal.height / 760) * span;
        const moved = Math.max(full.lo - drag.v0, Math.min(full.hi - drag.v1, shift));
        view.v0 = drag.v0 + moved; view.v1 = drag.v1 + moved; render();
      });
      render();
      const left = makeEl("div", "log-left"); left.append(bar, holder);
      layout.append(left, side);
      card.append(layout);
    } catch (error) {
      body.className = "tool-error";
      body.textContent = error.message;
    }
  }

  window.openWellLog = show;
  window.refreshWellLogs = refreshList;
  window.wellLogs = () => knownLogs;
  refreshList();

  // Under an answer that came from a log file, offer the chart with the depths from the answer highlighted.
  const previous = window.renderAnswerBody;
  window.renderAnswerBody = function (body, text) {
    previous(body, text);
    const item = knownLogs.find((log) => String(text).includes(log.name));
    if (!item) return;
    const clean = String(text).replace(/[\d,]+\s+(samples?|points?|readings?|rows?)/gi, "");
    const span = clean.match(/between\s+([\d,]+(?:\.\d+)?)\s*(?:ft|m)?\s+and\s+([\d,]+(?:\.\d+)?)/i);
    const inside = span ? span.slice(1, 3).map((v) => Number(v.replace(/,/g, ""))) : ((clean.match(/\d{1,3}(?:,\d{3})+|\d{4,6}/g) || [])
      .map((value) => Number(value.replace(/,/g, "")))
      .filter((value) => value >= item.start && value <= item.stop));
    const highlight = inside.length ? { top: Math.min(...inside), base: Math.max(...inside) } : null;
    const chart = makeEl("button", "secondary-button schematic-ask", "Show on log chart");
    chart.type = "button";
    chart.addEventListener("click", () => show(item.name, highlight));
    body.append(document.createElement("br"), chart);
  };
})();
