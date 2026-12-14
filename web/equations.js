// Settings > Equations (admins only): add engineering equations that Drilling engineer mode can solve.
// Equations are plain data kept by the server and checked there; a formula can only do arithmetic.
(function () {
  const nav = document.querySelector(".settings-nav");
  if (!nav) return;
  const tab = makeEl("button", "", "Equations");
  tab.type = "button";
  tab.setAttribute("role", "tab");
  tab.dataset.settingsTab = "equations";
  tab.setAttribute("aria-selected", "false");
  tab.addEventListener("click", () => showSettingsTab("equations"));
  nav.append(tab);
  const pane = makeEl("section", "settings-pane");
  pane.dataset.settingsPane = "equations";
  pane.hidden = true;
  document.querySelector('[data-settings-pane="appearance"]').after(pane);

  async function call(url, method = "GET", body) {
    const response = await fetch(url, {
      method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That did not work. Check the fields.");
    return data;
  }
  const field = (placeholder, wide) => {
    const input = makeEl("input");
    input.placeholder = placeholder;
    if (wide) input.classList.add("eq-wide");
    return input;
  };

  async function render() {
    pane.replaceChildren(makeEl("p", "tools-intro", "Loading..."));
    try {
      const { equations, functions } = await call("/api/equation-settings");
      pane.replaceChildren(makeEl("p", "tools-intro",
        "Add an equation and Drilling engineer mode will solve it when someone asks. The answer shows the formula, the values used and the working. Values come from the question, or from a default you set here; a missing value is asked for, never guessed."));

      const form = makeEl("form", "rule-form eq-form");
      const name = field("Equation name, e.g. Bottomhole pressure");
      const unit = field("Result unit, e.g. psi");
      const formula = field("Formula, e.g. BHP = 0.052*MW*TVD + SIDPP", true);
      const keywords = field("Words that trigger it, separated by commas: bottomhole pressure, bhp", true);
      const notes = field("Note shown under the answer (optional)", true);
      const varsBox = makeEl("div", "eq-vars eq-wide");
      const hint = makeEl("p", "tool-note eq-wide",
        `Use + - * / ^ ( ) and the functions: ${functions.join(", ")}, plus pi. Then list every variable the formula uses: as many as you need, each with its own unit, default and test value.`);
      let editingId = null;
      const vars = [];  // one entry per variable card: {symbol, label, unit, default, alts, test, card}
      const labelled = (text, input) => {
        const wrap = makeEl("label", "eq-field");
        wrap.append(makeEl("span", "", text), input);
        return wrap;
      };
      const addVar = (data = {}) => {
        const v = { symbol: field("e.g. MW"), label: field("e.g. mud weight"), unit: field("e.g. ppg"),
                    default: field("leave empty to always ask"), alts: field("m*3.28084, sandstone=55.5"), test: field("e.g. 12") };
        v.symbol.value = data.symbol || ""; v.label.value = data.label || ""; v.unit.value = data.unit || "";
        v.default.value = data.default === null || data.default === undefined ? "" : data.default; v.alts.value = data.alts || "";
        const card = makeEl("div", "eq-var-card");
        const remove = makeEl("button", "danger-button eq-var-remove", "Remove");
        remove.type = "button";
        remove.addEventListener("click", () => { vars.splice(vars.indexOf(v), 1); card.remove(); });
        const top = makeEl("div", "eq-var-top");
        top.append(labelled("Variable name (as in the formula)", v.symbol), remove);
        card.append(top, labelled("Meaning (shown in questions and answers)", v.label), labelled("Unit", v.unit),
                    labelled("Default value (optional)", v.default), labelled("Test value (for the Test button)", v.test),
                    labelled("Other ways to enter it (optional)", v.alts));
        v.card = card;
        vars.push(v);
        varsBox.append(card);
        return v;
      };
      const readSymbols = () => {
        const expression = formula.value.includes("=") ? formula.value.split("=").slice(1).join("=") : formula.value;
        const found = [];
        (expression.match(/[A-Za-z_][A-Za-z0-9_]*/g) || []).forEach((word) => {
          if (!functions.includes(word) && word !== "pi" && word !== "e" && !found.includes(word)) found.push(word);
        });
        return found;
      };
      const detect = () => {
        readSymbols().forEach((symbol) => { if (!vars.some((v) => v.symbol.value.trim() === symbol)) addVar({ symbol }); });
      };
      formula.addEventListener("change", detect);  // adds a card for each new variable; never removes one
      const addButton = makeEl("button", "secondary-button", "+ Add variable");
      addButton.type = "button";
      addButton.addEventListener("click", () => addVar().symbol.focus());
      const detectButton = makeEl("button", "secondary-button", "Fill from formula");
      detectButton.type = "button";
      detectButton.addEventListener("click", detect);
      const varsBar = makeEl("div", "auth-actions eq-wide eq-vars-bar");
      varsBar.append(makeEl("b", "", "Variables"), addButton, detectButton);
      const payload = () => {
        const test = {};
        vars.forEach((v) => { if (v.test.value.trim() && v.symbol.value.trim()) test[v.symbol.value.trim()] = v.test.value.trim(); });
        return {
          name: name.value, formula: formula.value, keywords: keywords.value, result_unit: unit.value, notes: notes.value,
          variables: vars.map((v) => ({ symbol: v.symbol.value.trim(), label: v.label.value, unit: v.unit.value,
                                        default: v.default.value.trim() || null, alts: v.alts.value })),
          test_values: test,
        };
      };
      const result = makeEl("div", "auth-result");
      const test = makeEl("button", "secondary-button", "Test");
      test.type = "button";
      const add = makeEl("button", "primary-button", "Add equation");
      add.type = "submit";
      const cancel = makeEl("button", "secondary-button", "Cancel edit");
      cancel.type = "button";
      cancel.hidden = true;
      cancel.addEventListener("click", () => render());
      test.addEventListener("click", async () => {
        try {
          const done = await call("/api/equation-settings/test", "POST", payload());
          result.replaceChildren(makeEl("p", "tool-note", `With your test values the result is ${done.result}${unit.value ? " " + unit.value : ""}. Nothing was saved.`));
        } catch (problem) { result.replaceChildren(makeEl("p", "tool-error", problem.message)); }
      });
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        try {
          await call(editingId ? `/api/equation-settings/${editingId}` : "/api/equation-settings", editingId ? "PUT" : "POST", payload());
          render();
        }
        catch (problem) { result.replaceChildren(makeEl("p", "tool-error", problem.message)); }
      });
      const buttons = makeEl("div", "auth-actions eq-wide");
      buttons.append(test, cancel, add);
      form.append(name, unit, formula, hint, varsBar, varsBox, keywords, notes, buttons);
      pane.append(form, result);

      const startEdit = (item) => {
        editingId = item.id;
        name.value = item.name; unit.value = item.result_unit || ""; formula.value = item.formula;
        keywords.value = item.keywords.join(", "); notes.value = item.notes || "";
        vars.splice(0).forEach((v) => v.card.remove());
        item.variables.forEach((v) => addVar(v));
        add.textContent = "Save changes"; cancel.hidden = false;
        result.replaceChildren(makeEl("p", "tool-note", `Editing "${item.name}". Change the formula or variables, then save.`));
        form.scrollIntoView({ behavior: "smooth", block: "start" });
      };
      equations.forEach((item) => {
        const actions = makeEl("span", "auth-actions");
        const edit = makeEl("button", "secondary-button", "Edit");
        edit.type = "button";
        edit.addEventListener("click", () => startEdit(item));
        const toggle = makeEl("button", "secondary-button", item.enabled === false ? "Turn on" : "Turn off");
        toggle.type = "button";
        toggle.addEventListener("click", async () => {
          try { await call(`/api/equation-settings/${item.id}/switch`, "POST", { on: item.enabled === false }); } catch (problem) { alert(problem.message); }
          render();
        });
        const remove = makeEl("button", "danger-button", "Remove");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          if (!confirm(`Remove "${item.name}"?`)) return;
          try { await call(`/api/equation-settings/${item.id}`, "DELETE"); } catch (problem) { alert(problem.message); }
          render();
        });
        if (item.builtin) actions.append(edit, toggle); else actions.append(edit, toggle, remove);
        pane.append(settingsRow(item.builtin ? `${item.name} (built in)` : item.name, `${item.formula}${item.result_unit ? " (" + item.result_unit + ")" : ""}${item.enabled === false ? " - off" : ""}`, actions));
      });
      if (!equations.length) pane.append(makeEl("p", "tool-note", "No equations of your own yet."));
    } catch (problem) {
      pane.replaceChildren(makeEl("p", "tool-error", problem.message));
    }
  }
  settingsRenderers.equations = render;
})();
