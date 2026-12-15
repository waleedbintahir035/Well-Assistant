// Well Replay: plays a report's dated operations log back as a depth-versus-time curve.
// Loaded after app.js (uses makeEl and selectedDocument). Every number comes from /api/documents/<name>/replay,
// which reads the report's own table; rows the report lacks stay visible as gaps.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const W = 720, H = 330, PAD = { l: 58, r: 16, t: 26, b: 34 };
  const KINDS = {
    "Weather": "#6aa9ff", "Losses": "#ff7a66", "Stuck or tight": "#f0b429",
    "Equipment": "#b48cff", "Decision": "#3ecf8e", "Well control": "#ff9f4a",
  };
  const SPEEDS = [["0.5x", 0.5], ["1x", 1], ["2x", 2], ["4x", 4], ["8x", 8]];
  const overlay = makeEl("div", "modal-overlay replay-overlay");
  overlay.hidden = true;
  document.body.append(overlay);
  let stop = () => {};

  const svgEl = (tag, attrs, parent) => {
    const el = document.createElementNS(NS, tag);
    Object.entries(attrs || {}).forEach(([key, value]) => el.setAttribute(key, value));
    if (parent) parent.append(el);
    return el;
  };
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const fmtDay = (date) => `${date.getUTCDate()} ${MONTHS[date.getUTCMonth()]}`;
  const pad = (n) => String(n).padStart(2, "0");

  function close() { stop(); overlay.hidden = true; overlay.replaceChildren(); }
  overlay.addEventListener("click", (event) => { if (event.target === overlay) close(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !overlay.hidden) close(); });

  function shell(filename) {
    overlay.replaceChildren();
    const card = makeEl("div", "modal replay-card");
    const head = makeEl("div", "modal-header");
    head.append(makeEl("h2", "", `Well replay - ${filename}`));
    const closer = makeEl("button", "icon-button", "x");
    closer.type = "button";
    closer.setAttribute("aria-label", "Close");
    closer.addEventListener("click", close);
    head.append(closer);
    card.append(head);
    overlay.append(card);
    overlay.hidden = false;
    return card;
  }

  async function open(filename) {
    stop();
    const card = shell(filename);
    const body = makeEl("p", "tools-intro", "Reading the operations log...");
    card.append(body);
    try {
      const response = await fetch(`/api/documents/${encodeURIComponent(filename)}/replay`);
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || "Could not build the replay.");
      const data = await response.json();
      if (!data.available) { body.textContent = data.reason; return; }
      body.remove();
      build(card, filename, data);
    } catch (error) {
      body.className = "tool-error";
      body.textContent = error.message;
    }
  }

  function build(card, filename, data) {
    const origin = new Date(`${data.origin}T00:00:00Z`);
    const total = data.total_min;
    const maxDepth = Math.ceil(data.max_md_m / 500) * 500 || 500;
    const x = (minute) => PAD.l + (minute / total) * (W - PAD.l - PAD.r);
    const y = (depth) => PAD.t + (depth / maxDepth) * (H - PAD.t - PAD.b);
    const steps = data.steps;
    const pins = steps.filter((s) => s.event);
    let minute = 0, playing = false, speed = 1, pauseAtEvents = true, frame = 0, last = 0, lastStop = -1e9;

    const layout = makeEl("div", "replay-layout");
    const left = makeEl("div", "replay-left");
    const side = makeEl("div", "replay-side");

    // chart
    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "replay-svg", role: "img",
      "aria-label": "Depth against time, with event markers" });
    for (let d = 0; d <= maxDepth; d += 500) {
      svgEl("line", { x1: PAD.l, x2: W - PAD.r, y1: y(d), y2: y(d), class: "rp-grid" }, svg);
      const label = svgEl("text", { x: PAD.l - 8, y: y(d) + 4, class: "rp-tick", "text-anchor": "end" }, svg);
      label.textContent = d.toLocaleString();
    }
    const unit = svgEl("text", { x: 12, y: 14, class: "rp-tick" }, svg);
    unit.textContent = "MD (m)";
    const daysTotal = Math.ceil(total / 1440);
    const every = daysTotal > 20 ? 5 : 2;
    for (let d = 0; d <= daysTotal; d += every) {
      const stamp = new Date(origin.getTime() + d * 86400000);
      svgEl("line", { x1: x(d * 1440), x2: x(d * 1440), y1: H - PAD.b, y2: H - PAD.b + 5, class: "rp-axis" }, svg);
      const label = svgEl("text", { x: x(d * 1440), y: H - PAD.b + 18, class: "rp-tick", "text-anchor": "middle" }, svg);
      label.textContent = fmtDay(stamp);
    }
    svgEl("line", { x1: PAD.l, x2: W - PAD.r, y1: H - PAD.b, y2: H - PAD.b, class: "rp-axis" }, svg);
    data.gaps.forEach((gap) => {
      const band = svgEl("rect", { x: x(gap.from_min), y: PAD.t, width: Math.max(2, x(gap.to_min) - x(gap.from_min)),
        height: H - PAD.t - PAD.b, class: "rp-gap" }, svg);
      svgEl("title", {}, band).textContent = `Not in the report: ${gap.hours} h`;
    });
    const curve = data.depth.map((p) => `${x(p.min).toFixed(1)},${y(p.md_m).toFixed(1)}`);
    svgEl("polyline", { points: curve.join(" "), class: "rp-line rp-line-future" }, svg);
    const played = svgEl("polyline", { points: "", class: "rp-line" }, svg);
    pins.forEach((step) => {
      const depthAt = data.depth.filter((p) => p.min <= step.stop_min).pop() || data.depth[0];
      const dot = svgEl("circle", { cx: x(step.stop_min), cy: y(depthAt.md_m), r: 4.5, class: "rp-pin",
        fill: KINDS[step.event] || "#999", tabindex: 0, role: "button",
        "aria-label": `${step.event} on ${step.date}` }, svg);
      svgEl("title", {}, dot).textContent = `${step.event}, ${step.date} ${step.from}`;
      const jump = () => { pause(); set(step.start_min); };
      dot.addEventListener("click", jump);
      dot.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); jump(); } });
      step.dot = dot;
    });
    const cursor = svgEl("line", { y1: PAD.t, y2: H - PAD.b, class: "rp-cursor" }, svg);
    const cursorDot = svgEl("circle", { r: 5.5, class: "rp-now" }, svg);
    const scrub = (event) => {
      const box = svg.getBoundingClientRect();
      const fraction = ((event.clientX - box.left) / box.width * W - PAD.l) / (W - PAD.l - PAD.r);
      set(Math.max(0, Math.min(total, Math.round(fraction * total / 15) * 15)));
    };
    let dragging = false;
    svg.addEventListener("pointerdown", (event) => {
      if (event.target.classList.contains("rp-pin")) return;
      dragging = true; pause(); scrub(event); svg.setPointerCapture(event.pointerId);
    });
    svg.addEventListener("pointermove", (event) => { if (dragging) scrub(event); });
    svg.addEventListener("pointerup", () => { dragging = false; });

    // controls
    const controls = makeEl("div", "replay-controls");
    const playButton = makeEl("button", "primary-button replay-play", "Play");
    playButton.type = "button";
    const slider = makeEl("input", "replay-slider");
    slider.type = "range"; slider.min = 0; slider.max = total; slider.step = 15; slider.value = 0;
    slider.setAttribute("aria-label", "Time through the well");
    const speedSelect = makeEl("select", "replay-speed");
    SPEEDS.forEach(([label, value]) => speedSelect.append(new Option(label, value)));
    speedSelect.setAttribute("aria-label", "Playback speed");
    const stopLabel = makeEl("label", "replay-check");
    const stopBox = makeEl("input"); stopBox.type = "checkbox"; stopBox.checked = true;
    stopLabel.append(stopBox, document.createTextNode(" Pause at events"));
    controls.append(playButton, slider, speedSelect, stopLabel);

    const legend = makeEl("div", "schematic-legend");
    Object.entries(KINDS).forEach(([name, color]) => {
      const key = makeEl("span", "schematic-key");
      const dot = makeEl("i", "replay-swatch"); dot.style.background = color;
      key.append(dot, document.createTextNode(name));
      legend.append(key);
    });
    const gapKey = makeEl("span", "schematic-key");
    gapKey.append(makeEl("i", "replay-swatch replay-swatch-gap"), document.createTextNode("Not in the report"));
    legend.append(gapKey);
    left.append(svg, controls, legend);

    // the moment
    const clock = makeEl("div", "replay-clock");
    const stats = makeEl("div", "replay-stats");
    const now = makeEl("div", "replay-now");
    const events = makeEl("div", "replay-events");
    const ask = makeEl("form", "replay-ask");
    const input = makeEl("input", "replay-ask-input");
    input.type = "text"; input.maxLength = 500; input.placeholder = "Ask about this moment";
    input.setAttribute("aria-label", "Ask about this moment");
    const send = makeEl("button", "secondary-button", "Ask");
    send.type = "submit";
    ask.append(input, send);
    const answer = makeEl("div", "replay-answer");
    answer.setAttribute("aria-live", "polite");
    side.append(clock, stats, now, events, makeEl("p", "tool-note replay-ask-note",
      "Answers use only what the report says up to this moment."), ask, answer);
    layout.append(left, side);
    card.append(layout);
    const notes = makeEl("details", "replay-notes");
    notes.append(makeEl("summary", "", "How this was built"));
    data.warnings.forEach((text) => notes.append(makeEl("p", "tool-note", text)));
    notes.append(makeEl("p", "tool-note",
      `Read from pages ${data.pages.first} to ${data.pages.last}: ${steps.length} entries over ${Math.round(total / 1440)} days.`));
    card.append(notes);

    function current() {
      let found = null;
      for (const step of steps) { if (step.start_min <= minute) found = step; else break; }
      return found;
    }
    function render() {
      const stamp = new Date(origin.getTime() + minute * 60000);
      clock.replaceChildren(
        makeEl("strong", "", `${fmtDay(stamp)} ${stamp.getUTCFullYear()}, ${pad(stamp.getUTCHours())}:${pad(stamp.getUTCMinutes())}`),
        makeEl("span", "replay-day", `Day ${Math.floor(minute / 1440) + 1}`));
      const seen = data.depth.filter((p) => p.min <= minute);
      const here = seen[seen.length - 1];
      played.setAttribute("points", seen.map((p) => `${x(p.min).toFixed(1)},${y(p.md_m).toFixed(1)}`).join(" "));
      cursor.setAttribute("x1", x(minute)); cursor.setAttribute("x2", x(minute));
      cursorDot.setAttribute("cx", x(minute)); cursorDot.setAttribute("cy", here ? y(here.md_m) : y(0));
      stats.replaceChildren(
        stat("Depth", here ? `${Math.round(here.md_m).toLocaleString()} m` : "not yet", here ? `${Math.round(here.md_ft).toLocaleString()} ft` : ""),
        stat("Events so far", String(pins.filter((s) => s.start_min <= minute).length), "from wording in the text"));
      const step = current();
      now.replaceChildren();
      if (step) {
        const gap = data.gaps.find((g) => g.from_min <= minute && minute < g.to_min);
        now.append(makeEl("p", "replay-when", `${step.from === step.to ? "All day" : `${step.from} to ${step.to}`}${step.phase ? `, phase ${step.phase}` : ""}`
          + (step.page ? `, page ${step.page}` : ", report's text block")));
        now.append(makeEl("p", "replay-text", gap ? "The report has no entry for this time." : step.text.slice(0, 520) + (step.text.length > 520 ? "..." : "")));
      }
      const past = pins.filter((s) => s.start_min <= minute).slice(-5).reverse();
      events.replaceChildren();
      if (past.length) events.append(makeEl("h3", "replay-h", "Latest events"));
      past.forEach((s) => {
        const row = makeEl("button", "replay-event");
        row.type = "button";
        const dot = makeEl("i", "replay-swatch"); dot.style.background = KINDS[s.event] || "#999";
        row.append(dot, makeEl("span", "", `${s.date.slice(5)} ${s.from}  ${s.event}${s.page ? `, p. ${s.page}` : ""}`));
        row.title = s.event_text || "";
        row.addEventListener("click", () => { pause(); set(s.start_min); });
        events.append(row);
      });
      pins.forEach((s) => s.dot.classList.toggle("rp-pin-future", s.start_min > minute));
      slider.value = minute;
    }
    function stat(label, value, note) {
      const box = makeEl("div", "replay-stat");
      box.append(makeEl("span", "replay-stat-label", label), makeEl("strong", "", value));
      if (note) box.append(makeEl("small", "", note));
      return box;
    }
    function set(value) { minute = value; render(); }
    function pause() { playing = false; cancelAnimationFrame(frame); playButton.textContent = minute >= total ? "Replay" : minute > 0 ? "Resume" : "Play"; }
    function tick(time) {
      if (!playing) return;
      const dt = Math.max(0, Math.min(time - last, 100));
      last = time;
      const before = minute;
      minute = Math.min(total, minute + dt / 1000 * speed * 720);
      if (pauseAtEvents) {
        const hit = pins.find((s) => s.start_min > before && s.start_min <= minute && s.start_min - lastStop >= 360);
        if (hit) { minute = hit.start_min; lastStop = minute; playing = false; }
      }
      if (minute >= total) playing = false;
      render();
      if (playing) frame = requestAnimationFrame(tick); else pause();
    }
    function play() {
      if (minute >= total) { minute = 0; lastStop = -1e9; }
      playing = true; playButton.textContent = "Pause"; last = performance.now();
      frame = requestAnimationFrame(tick);
    }
    stop = pause;
    playButton.addEventListener("click", () => (playing ? pause() : play()));
    slider.addEventListener("input", () => { pause(); set(Number(slider.value)); });
    speedSelect.addEventListener("change", () => { speed = Number(speedSelect.value); });
    stopBox.addEventListener("change", () => { pauseAtEvents = stopBox.checked; });
    ask.addEventListener("submit", async (event) => {
      event.preventDefault();
      const question = input.value.trim();
      if (question.length < 2) return;
      pause();
      send.disabled = true;
      answer.replaceChildren(makeEl("p", "tool-note", "Reading the log up to this moment..."));
      try {
        const response = await fetch("/api/replay/ask", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ document: filename, minute: Math.round(minute), question,
            provider: typeof provider !== "undefined" ? provider : null }),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "No answer.");
        answer.replaceChildren(makeEl("p", "replay-answer-text", result.answer),
          makeEl("p", "tool-note", `Answered as of ${result.moment.when}, using ${result.evidence.length} rows from the report. Nothing after this moment was shown to the model.`));
      } catch (error) {
        answer.replaceChildren(makeEl("p", "tool-error", error.message));
      } finally {
        send.disabled = false;
      }
    });
    render();
  }

  const button = makeEl("button", "icon-button schematic-button replay-button", "Replay");
  button.type = "button";
  button.title = "Play this report's drilling history back day by day";
  button.addEventListener("click", () => { if (selectedDocument && !/\.las$/i.test(selectedDocument)) open(selectedDocument); });
  const clear = document.querySelector("#clear-chat");
  clear.before(button);
  window.openWellReplay = open;
})();
