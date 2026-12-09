// Sign-in screen (email + password + 6-digit authenticator code), invite enrolment, and the admin panel.
// Loaded after app.js and uses its helpers (makeEl, settingsRow, settingsRenderers, showSettingsTab).
(function () {
  const overlay = makeEl("div", "modal-overlay auth-overlay");
  overlay.hidden = true;
  document.body.append(overlay);
  let me = null;

  async function api(path, method, body) {
    const response = await fetch(path, {
      method: method || "GET",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "Something went wrong. Try again.");
    return data;
  }

  function field(label, type, extra) {
    const wrap = makeEl("label", "auth-field");
    wrap.append(makeEl("span", "", label));
    const input = makeEl("input");
    input.type = type;
    Object.assign(input, extra || {});
    wrap.append(input);
    return { wrap, input };
  }

  function card(title, intro) {
    overlay.replaceChildren();
    const box = makeEl("form", "modal auth-card");
    box.append(makeEl("h2", "", title));
    if (intro) box.append(makeEl("p", "auth-intro", intro));
    overlay.append(box);
    overlay.hidden = false;
    return box;
  }

  function submitButton(form, label, work) {
    const error = makeEl("p", "tool-error auth-error");
    const button = makeEl("button", "primary-button", label);
    button.type = "submit";
    form.append(error, button);
    let busy = false;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (busy) return; // ignore a second submit while the first is running
      busy = true;
      button.disabled = true;
      error.textContent = "";
      try { await work(); } catch (problem) { error.textContent = problem.message; button.disabled = false; busy = false; }
    });
  }

  function showLogin() {
    const form = card("Sign in", "Enter your email and password.");
    const email = field("Email", "email", { autocomplete: "username", required: true });
    const password = field("Password", "password", { autocomplete: "current-password", required: true });
    form.append(email.wrap, password.wrap);
    submitButton(form, "Next", async () => {
      const { token } = await api("/api/auth/password", "POST", { email: email.input.value, password: password.input.value });
      showCode(token, email.input.value);
    });
    email.input.focus();
  }

  // Step 2, like Google's: only the 6-digit code from the authenticator app.
  function showCode(token, emailAddress) {
    const form = card("2-Step Verification", `Open your authenticator app and enter the 6-digit code for ${emailAddress}.`);
    const code = field("6-digit code", "text", { inputMode: "numeric", autocomplete: "one-time-code", maxLength: 7, required: true, placeholder: "123456" });
    code.input.classList.add("auth-code");
    form.append(code.wrap);
    const back = makeEl("button", "secondary-button", "Back");
    back.type = "button";
    back.addEventListener("click", showLogin);
    submitButton(form, "Verify", async () => {
      await api("/api/auth/code", "POST", { token, code: code.input.value });
      location.reload();
    });
    form.append(back);
    code.input.focus();
  }

  function showSetup() {
    const form = card("Create the first admin", "No account exists yet. Enter the admin's email; next you scan a QR code and choose a password.");
    const email = field("Admin email", "email", { autocomplete: "username", required: true });
    form.append(email.wrap);
    submitButton(form, "Continue", async () => {
      const { token } = await api("/api/auth/setup", "POST", { email: email.input.value });
      await showEnrol(token);
    });
  }

  async function showEnrol(token) {
    let info;
    try { info = await api(`/api/auth/invite/${encodeURIComponent(token)}`); }
    catch (problem) {
      const form = card("This link cannot be used", problem.message);
      const back = makeEl("button", "secondary-button", "Go to sign in");
      back.type = "button";
      back.addEventListener("click", () => { window.history.replaceState(null, "", "/"); showLogin(); });
      form.append(back);
      return;
    }
    const form = card("Set up your account", `${info.email}: scan this QR code with an authenticator app (Google or Microsoft Authenticator, Authy, 1Password...).`);
    const image = makeEl("img", "auth-qr");
    image.src = info.qr;
    image.alt = "QR code for your authenticator app";
    form.append(image);
    const manual = makeEl("p", "auth-intro", "Cannot scan? Enter this key by hand: ");
    manual.append(makeEl("code", "", info.secret));
    form.append(manual);
    const password = field("Choose a password (10+ characters)", "password", { autocomplete: "new-password", required: true, minLength: 10 });
    const code = field("Code shown in the app", "text", { inputMode: "numeric", autocomplete: "one-time-code", maxLength: 7, required: true });
    form.append(password.wrap, code.wrap);
    submitButton(form, "Activate and sign in", async () => {
      await api("/api/auth/accept", "POST", { token, password: password.input.value, code: code.input.value });
      window.history.replaceState(null, "", "/");
      location.reload();
    });
  }

  // ---- admin panel (Settings > Users) ----
  async function renderAdmin() {
    const pane = document.querySelector('[data-settings-pane="admin"]');
    pane.replaceChildren(makeEl("p", "tools-intro", "Loading..."));
    try {
      const { users, mail } = await api("/api/admin/users");
      pane.replaceChildren(makeEl("p", "tools-intro", mail
        ? "Add a person's email. They get an email with a QR code and a setup link."
        : "Add a person's email. No mail server is set up (SMTP_HOST), so you will get a setup link to send them yourself."));
      const form = makeEl("form", "auth-add");
      const email = makeEl("input");
      email.type = "email"; email.required = true; email.placeholder = "name@company.com";
      const role = makeEl("select");
      ["user", "admin"].forEach((name) => role.append(new Option(name, name)));
      const add = makeEl("button", "primary-button", "Invite");
      add.type = "submit";
      form.append(email, role, add);
      const result = makeEl("div", "auth-result");
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        add.disabled = true;
        try {
          const made = await api("/api/admin/users", "POST", { email: email.value, role: role.value });
          await renderAdmin();
          const target = document.querySelector('[data-settings-pane="admin"] .auth-result');
          target.append(makeEl("p", "tool-note", made.message));
          const link = makeEl("input", "auth-link");
          link.readOnly = true; link.value = made.link;
          link.addEventListener("focus", () => link.select());
          target.append(link);
        } catch (problem) { result.replaceChildren(makeEl("p", "tool-error", problem.message)); add.disabled = false; }
      });
      pane.append(form, result);
      users.forEach((user) => {
        const actions = makeEl("span", "auth-actions");
        const toggle = makeEl("button", "secondary-button", user.status === "disabled" ? "Enable" : "Disable");
        toggle.type = "button";
        toggle.addEventListener("click", async () => {
          try { await api(`/api/admin/users/${encodeURIComponent(user.email)}/disable`, "POST", { disabled: user.status !== "disabled" }); }
          catch (problem) { alert(problem.message); }
          renderAdmin();
        });
        const remove = makeEl("button", "danger-button", "Remove");
        remove.type = "button";
        remove.addEventListener("click", async () => {
          if (!confirm(`Remove ${user.email}?`)) return;
          try { await api(`/api/admin/users/${encodeURIComponent(user.email)}`, "DELETE"); }
          catch (problem) { alert(problem.message); }
          renderAdmin();
        });
        actions.append(toggle, remove);
        pane.append(settingsRow(user.email, `${user.role} - ${user.status === "invited" ? "invited, not set up yet (invite again to make a new link)" : user.status}`, actions));
      });
    } catch (problem) {
      pane.replaceChildren(makeEl("p", "tool-error", problem.message));
    }
  }

  function addSettingsParts() {
    const baseAccount = settingsRenderers.account;
    settingsRenderers.account = async () => {
      await baseAccount();
      const out = makeEl("button", "secondary-button", "Sign out");
      out.type = "button";
      out.addEventListener("click", async () => { await api("/api/auth/logout", "POST"); location.reload(); });
      document.querySelector('[data-settings-pane="account"]').prepend(settingsRow("Signed in as", `${me.email} (${me.role})`, out));
    };
    if (me.role !== "admin") return;
    const tab = makeEl("button", "", "Users");
    tab.type = "button"; tab.setAttribute("role", "tab"); tab.dataset.settingsTab = "admin"; tab.setAttribute("aria-selected", "false");
    tab.addEventListener("click", () => showSettingsTab("admin"));
    document.querySelector(".settings-nav").append(tab);
    const pane = makeEl("section", "settings-pane");
    pane.dataset.settingsPane = "admin"; pane.hidden = true;
    document.querySelector('[data-settings-pane="appearance"]').after(pane);
    settingsRenderers.admin = renderAdmin;
  }

  // Any API call that comes back "sign in required" sends the person to the sign-in screen.
  const realFetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const response = await realFetch(...args);
    if (response.status === 401 && overlay.hidden && !String(args[0]).startsWith("/api/auth/")) showLogin();
    return response;
  };

  (async function start() {
    const invite = new URLSearchParams(location.search).get("invite");
    let status;
    try { status = await api("/api/auth/status"); } catch (problem) { return; }
    if (!status.enabled) return;
    if (invite && !status.user) return showEnrol(invite);
    if (status.setup_needed) return showSetup();
    if (!status.user) return showLogin();
    me = status.user;
    // Ordinary users can chat and see their account and appearance; the rest is hidden (the server enforces it too).
    if (me.role !== "admin") document.body.classList.add("role-user");
    addSettingsParts();
  })();
})();
