// Look of the Settings drawer: icon tabs and a profile card. Display only; the settings logic is untouched.
(function () {
  const drawer = document.querySelector(".settings-drawer");
  if (!drawer) return;
  const ICONS = {
    account: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zm-8 8c0-4 4-6 8-6s8 2 8 6",
    notifications: "M6 16V11a6 6 0 1 1 12 0v5l2 2H4zm4 4h4",
    appearance: "M12 3v2m0 14v2M3 12h2m14 0h2M6 6l1.5 1.5m9 9L18 18M6 18l1.5-1.5m9-9L18 6M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
    equations: "M18 5H7l6 7-6 7h11",
    rules: "M4 6h10M4 12h16M4 18h8m4-12 2 2 3-3",
    admin: "M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zm-6 9c0-3 3-5 6-5m5-1a3 3 0 1 0 0-6m1 6c3 0 5 2 5 5",
  };
  const NS = "http://www.w3.org/2000/svg";

  function decorateTabs() {
    drawer.querySelectorAll("[data-settings-tab]").forEach((tab) => {
      if (tab.querySelector("svg")) return;
      const icon = document.createElementNS(NS, "svg");
      icon.setAttribute("viewBox", "0 0 24 24");
      icon.setAttribute("aria-hidden", "true");
      const path = document.createElementNS(NS, "path");
      path.setAttribute("d", ICONS[tab.dataset.settingsTab] || ICONS.account);
      icon.append(path);
      tab.prepend(icon);
    });
  }

  // "Signed in as <email> (role)" becomes a profile card with initials.
  function decorateProfile() {
    const pane = drawer.querySelector('[data-settings-pane="account"]');
    if (!pane || pane.querySelector(".profile-card")) return;
    const row = [...pane.querySelectorAll(".settings-row")].find((r) => /Signed in as/.test(r.textContent));
    if (!row) return;
    const detail = row.querySelector(".settings-row-text span").textContent;
    const match = detail.match(/^(.*?)\s*\((.*)\)$/);
    const email = match ? match[1] : detail, role = match ? match[2] : "";
    const card = makeEl("div", "profile-card");
    const avatar = makeEl("div", "profile-avatar", (email[0] || "?").toUpperCase());
    const text = makeEl("div", "profile-text");
    text.append(makeEl("b", "", email.split("@")[0]), makeEl("span", "", email));
    if (role) text.append(makeEl("em", `profile-role role-${role}`, role));
    card.append(avatar, text);
    const button = row.querySelector("button");
    if (button) card.append(button);
    row.replaceWith(card);
  }

  const refresh = () => { decorateTabs(); decorateProfile(); };
  new MutationObserver(refresh).observe(drawer, { childList: true, subtree: true });
  refresh();
})();
