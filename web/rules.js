// Settings > Alert rules: people add their own checks ("Perforation: md_top_ft is greater than 15000").
// Rules are plain data kept by the server; the built-in impossible-value checks always stay on.
(function () {
  const nav = document.querySelector(".settings-nav");
  if (!nav) return;
  const tab = makeEl("button", "", "Alert rules");
  tab.type = "button";
  tab.setAttribute("role", "tab");
  tab.dataset.settingsTab = "rules";
  tab.setAttribute("aria-selected", "false");
  tab.addEventListener("click", () => showSettingsTab("rules"));
  nav.append(tab);
  const pane = makeEl("section", "settings-pane");
  pane.dataset.settingsPane = "rules";
  pane.hidden = true;
  document.querySelector('[data-settings-pane="appearance"]').after(pane);

  async function call(url, method = "GET", body) {
    const response = await fetch(url, {
      method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "That did not work.");
    return data;
  }

  async function render() {
    pane.replaceChildren(makeEl("p", "tools-intro", "Loading..."));
    try {
      const { rules, fields, ops } = await call("/api/alert-rules");
      pane.replaceChildren(makeEl("p", "tools-intro",
        "Add your own checks. The built-in checks for impossible values (a base shallower than its top, and so on) always run. A finding is sent once, like the others."));

      const form = makeEl("form", "rule-form");
      const section = makeEl("select"), field = makeEl("select"), op = makeEl("select"), severity = makeEl("select");
      const value = makeEl("input");
      value.placeholder = "value"; value.required = true;
      Object.keys(fields).forEach((name) => section.append(new Option(name, name)));
      Object.entries(ops).forEach(([key, text]) => op.append(new Option(text, key)));
      ["warning", "error"].forEach((name) => severity.append(new Option(name, name)));
      const fillFields = () => { field.replaceChildren(...(fields[section.value] || []).map((name) => new Option(name, name))); };
      section.addEventListener("change", fillFields);
      fillFields();
      const test = makeEl("button", "secondary-button", "Test");
      test.type = "button";
      const add = makeEl("button", "primary-button", "Add rule");
      add.type = "submit";
      const result = makeEl("div", "auth-result");
      const values = () => ({ section: section.value, field: field.value, op: op.value, value: value.value, severity: severity.value });
      test.addEventListener("click", async () => {
        try {
          const found = await call("/api/alert-rules/preview", "POST", values());
          result.replaceChildren(makeEl("p", "tool-note", `This rule would flag ${found.count} row(s) in your indexed reports. Nothing is sent.`));
          found.examples.forEach((item) => result.append(makeEl("p", "tool-note", `${item.report}, page ${item.page}: ${item.message}`)));
        } catch (problem) { result.replaceChildren(makeEl("p", "tool-error", problem.message)); }
      });
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        try { await call("/api/alert-rules", "POST", values()); render(); }
        catch (problem) { result.replaceChildren(makeEl("p", "tool-error", problem.message)); }
      });
      if (!section.options.length) {
        pane.append(makeEl("p", "tool-note", "Index a report first: the form offers the sections and columns found in your reports."));
      } else {
        form.append(section, field, op, value, severity, test, add);
        pane.append(form, result);
      }

      rules.forEach((rule) => {
        const actions = makeEl("span", "auth-actions");
        const toggle = makeEl("button", "secondary-button", rule.enabled ? "Turn off" : "Turn on");
        toggle.type = "button";
        toggle.addEventListener("click", async () => {
          try { await call(`/api/alert-rules/${rule.id}/switch`, "POST", { on: !rule.enabled }); } catch (problem) { alert(problem.message); }
          render();
        });
        const remove = makeEl("button", "danger-button", "Remove");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          if (!confirm("Remove this rule?")) return;
          try { await call(`/api/alert-rules/${rule.id}`, "DELETE"); } catch (problem) { alert(problem.message); }
          render();
        });
        actions.append(toggle, remove);
        pane.append(settingsRow(rule.name, `${rule.severity}${rule.enabled ? "" : " - off"}`, actions));
      });
      if (!rules.length) pane.append(makeEl("p", "tool-note", "No rules of your own yet."));
    } catch (problem) {
      pane.replaceChildren(makeEl("p", "tool-error", problem.message));
    }
  }
  settingsRenderers.rules = render;
})();
