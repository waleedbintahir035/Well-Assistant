const filesView = document.querySelector("#files-view");
const filesGrid = document.querySelector("#files-grid");
const openUploadButton = document.querySelector("#open-upload");
const uploadModal = document.querySelector("#upload-modal");
const closeUploadButton = document.querySelector("#close-upload");

const deleteModal = document.querySelector("#delete-modal");
const closeDeleteButton = document.querySelector("#close-delete");
const cancelDeleteButton = document.querySelector("#cancel-delete");
const confirmDeleteButton = document.querySelector("#confirm-delete");
const deleteModalName = document.querySelector("#delete-modal-name");
const deleteStatus = document.querySelector("#delete-status");

const chatView = document.querySelector("#chat-view");
const backToFilesButton = document.querySelector("#back-to-files");
const chatDocNameText = document.querySelector("#chat-doc-name-text");

const form = document.querySelector("#chat-form");
const promptInput = document.querySelector("#prompt");
const sendButton = document.querySelector("#send-button");
const messagesElement = document.querySelector("#messages");
const welcome = document.querySelector("#welcome");
const documentInput = document.querySelector("#document-file");
const filePickerLabel = document.querySelector("#file-picker-label");
const uploadButton = document.querySelector("#upload-document");
const uploadStatus = document.querySelector("#upload-status");
const uploadProgress = document.querySelector("#upload-progress");
const referenceContent = document.querySelector("#reference-content");
const modePicker = document.querySelector("#mode-picker");
const modePickerButton = document.querySelector("#mode-picker-button");
const modePickerLabel = document.querySelector("#mode-picker-label");
const modeMenu = document.querySelector("#mode-menu");
const modeMenuItems = document.querySelectorAll("#mode-menu .mode-menu-item");
const providerPicker = document.querySelector("#provider-picker");
const providerButton = document.querySelector("#provider-picker-button");
const providerLabel = document.querySelector("#provider-picker-label");
const providerMenu = document.querySelector("#provider-menu");
const providerItems = document.querySelectorAll("#provider-menu .mode-menu-item");

const COPY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 9h10v10H9zM5 15V5h10" /></svg>';
const CHECK_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 5 5 9-10" /></svg>';

// Each report keeps its own chat (id + history), keyed by filename, so
// leaving a report's chat to browse "All reports" and coming back to the
// same report restores exactly where that conversation left off. Only
// "New chat" resets the current report's entry. Persisted in sessionStorage
// so it also survives a reload of this tab.
let chatsByDocument = JSON.parse(sessionStorage.getItem("chatsByDocument") || "{}");
let chatId = null;
let history = [];
let busy = false;
// The mode and model pickers are hidden: the app always uses LLM search and the default model.
let searchMode = "llm";
// Which model backend writes answers ("gemini" | "ollama"); set from /health.
let provider = null;
let providerInfo = null;
// The report the current chat is scoped to. Nothing in the chat view can
// run until this is set - selectDocument() is the only thing that sets it,
// and every /api/chat request below sends it as source_document so the
// backend can never pull in another report's content for this session
// (see agent/planning.py's forced_source_document).
let selectedDocument = sessionStorage.getItem("selectedDocument") || null;

function persistChats() {
  sessionStorage.setItem("chatsByDocument", JSON.stringify(chatsByDocument));
}

// Loads filename's existing chat (chatId + history) into the active chatId/
// history variables, or starts a fresh one if this report has never been
// chatted about yet.
function loadChatFor(filename) {
  const existing = chatsByDocument[filename];
  if (existing) {
    chatId = existing.chatId;
    history = existing.history;
  } else {
    chatId = crypto.randomUUID();
    history = [];
    chatsByDocument[filename] = { chatId, history };
    persistChats();
  }
}

function showView(view) {
  filesView.hidden = view !== "files";
  chatView.hidden = view !== "chat";
}

function openUploadModal() {
  uploadModal.hidden = false;
  const summary = document.querySelector("#upload-summary");
  summary.hidden = true;
  summary.replaceChildren();
}

// Shown once indexing finishes: what the system found in the report.
async function showUploadSummary(filename) {
  const summary = document.querySelector("#upload-summary");
  try {
    const response = await fetch(`/api/documents/${encodeURIComponent(filename)}/overview`);
    if (!response.ok) throw new Error("no overview");
    const o = await response.json();
    summary.replaceChildren();
    const title = document.createElement("h3");
    title.textContent = `${filename} is ready`;
    const chips = document.createElement("div");
    chips.className = "summary-chips";
    const addChip = (text, warn = false) => {
      const chip = document.createElement("span");
      chip.className = warn ? "summary-chip warn" : "summary-chip";
      chip.textContent = text;
      chips.append(chip);
    };
    addChip(`${o.pages} page${o.pages === 1 ? "" : "s"}`);
    if (o.tables) addChip(`${o.tables} table${o.tables === 1 ? "" : "s"}`);
    if (o.sections.length) addChip(`${o.sections.length} data sections`);
    if (o.pages && o.scanned_pages / o.pages > 0.5) addChip("Scanned - read with OCR");
    if (o.anomalies && o.anomalies.length) addChip(`${o.anomalies.length} data issue${o.anomalies.length === 1 ? "" : "s"} found`, true);
    summary.append(title, chips);
    if (o.facts.length) {
      const facts = document.createElement("dl");
      facts.className = "summary-facts";
      o.facts.forEach(({ label, value }) => {
        const dt = document.createElement("dt");
        dt.textContent = label;
        const dd = document.createElement("dd");
        dd.textContent = value;
        facts.append(dt, dd);
      });
      summary.append(facts);
    }
    if (o.sections.length) {
      const found = document.createElement("p");
      found.className = "summary-try";
      found.textContent = `Found: ${o.sections.slice(0, 6).map((s) => `${s.section} (${s.count})`).join(", ")}`;
      summary.append(found);
    }
    if (o.anomalies && o.anomalies.length) {
      const box = buildAnomalyWarning(o.anomalies.slice(0, 5).map((item) => ({ ...item, source_document: filename })));
      box.querySelector("strong").textContent = `Data check: ${o.anomalies.length} impossible value${o.anomalies.length === 1 ? "" : "s"} found`;
      summary.append(box);
    }
    const actions = document.createElement("div");
    actions.className = "summary-actions";
    const chat = document.createElement("button");
    chat.type = "button";
    chat.className = "primary-button";
    chat.textContent = "Start chatting";
    chat.addEventListener("click", () => {
      closeUploadModal();
      selectDocument(filename);
    });
    const close = document.createElement("button");
    close.type = "button";
    close.className = "secondary-button";
    close.textContent = "Close";
    close.addEventListener("click", closeUploadModal);
    actions.append(chat, close);
    summary.append(actions);
    summary.hidden = false;
  } catch (error) {
    // No summary available; fall back to just closing the dialog.
    closeUploadModal();
  }
}

// True while a report is being indexed. Closing the modal then would hide the
// only progress display for a job that can take many minutes.
let uploadInProgress = false;

function closeUploadModal() {
  if (uploadInProgress) return;
  uploadModal.hidden = true;
}

async function fetchDocuments() {
  const response = await fetch("/api/documents");
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || "Could not load indexed reports.");
  return result.documents || [];
}

const DOC_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 7h11v12a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1V7Zm-3 3h3M5 13v6a1 1 0 0 0 1 1h2" /></svg>';
const CHAT_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v11H9l-5 4V5Z" /></svg>';
const DELETE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M10 11v6m4-6v6M6 7l1 13h10l1-13M9 7V4h6v3" /></svg>';

// The report (or well log) awaiting confirmation in the delete modal.
let pendingDeleteName = null;
let pendingDeleteIsLog = false;

// The landing screen shows either the indexed reports or the uploaded LAS well logs.
let filesTab = sessionStorage.getItem("filesTab") === "logs" ? "logs" : "files";
const CHART_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4v16h16M8 16V9m4 7V6m4 10v-5" /></svg>';

function setFilesTab(tab) {
  filesTab = tab === "logs" ? "logs" : "files";
  sessionStorage.setItem("filesTab", filesTab);
  document.querySelectorAll(".view-toggle [data-tab]").forEach((button) => {
    button.setAttribute("aria-selected", String(button.dataset.tab === filesTab));
    button.parentElement.dataset.active = filesTab;
  });
  document.querySelector("#files-title").textContent = filesTab === "logs" ? "Your well logs" : "Your well reports";
  document.querySelector("#files-subtitle").textContent = filesTab === "logs"
    ? "Chart a LAS log, or chat about just that log. Upload a .las file with Upload document."
    : "Select a report to chat about just that report, or upload a new one.";
  renderFilesGrid();
}

function openDeleteModal(filename, isLog = false) {
  pendingDeleteName = filename;
  pendingDeleteIsLog = isLog;
  document.querySelector("#delete-modal-title").textContent = isLog ? "Delete log?" : "Delete report?";
  document.querySelector("#delete-modal-tail").textContent = isLog ? "its saved data" : "its indexed data";
  deleteModalName.textContent = filename;
  deleteStatus.textContent = "";
  deleteModal.hidden = false;
}

function closeDeleteModal() {
  if (confirmDeleteButton.disabled) return; // mid-request; let it finish
  pendingDeleteName = null;
  deleteModal.hidden = true;
}

// Drops a deleted report's own chat and, if it was the open report, returns
// the user to the files view instead of leaving a dangling chat behind.
function forgetDocument(filename) {
  delete chatsByDocument[filename];
  persistChats();
  if (selectedDocument === filename) {
    selectedDocument = null;
    sessionStorage.removeItem("selectedDocument");
    showView("files");
  }
}

async function renderLogsGrid() {
  const response = await fetch("/api/logs");
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.detail || "Could not load the well logs.");
  filesGrid.replaceChildren();
  if (!result.logs.length) {
    const empty = document.createElement("div");
    empty.className = "files-empty";
    empty.textContent = "No well logs yet. Upload a .las file to get started.";
    filesGrid.append(empty);
    return;
  }
  result.logs.forEach((log) => {
    const card = document.createElement("div");
    card.className = "file-card";
    const icon = document.createElement("span");
    icon.className = "file-card-icon";
    icon.innerHTML = CHART_ICON;
    const info = document.createElement("div");
    info.className = "file-card-info";
    const name = document.createElement("div");
    name.className = "file-card-name";
    name.textContent = log.name;
    const status = document.createElement("div");
    status.className = "file-card-status";
    status.textContent = `${log.well || "Unnamed well"} · ${Math.round(log.start).toLocaleString()}-${Math.round(log.stop).toLocaleString()} ${log.depth_unit} · ${log.curves.join(", ")}`;
    info.append(name, status);
    const chartButton = document.createElement("button");
    chartButton.type = "button";
    chartButton.className = "file-card-chat";
    chartButton.innerHTML = `${CHART_ICON}<span>Chart</span>`;
    chartButton.addEventListener("click", () => window.openWellLog && window.openWellLog(log.name));
    const chatButton = document.createElement("button");
    chatButton.type = "button";
    chatButton.className = "file-card-chat";
    chatButton.innerHTML = `${CHAT_ICON}<span>Chat</span>`;
    chatButton.addEventListener("click", () => selectDocument(log.name));
    const deleteButton = document.createElement("button");
    deleteButton.type = "button";
    deleteButton.className = "file-card-delete";
    deleteButton.title = "Delete log";
    deleteButton.setAttribute("aria-label", `Delete ${log.name}`);
    deleteButton.innerHTML = DELETE_ICON;
    deleteButton.addEventListener("click", () => openDeleteModal(log.name, true));
    const actions = document.createElement("div");
    actions.className = "file-card-actions";
    actions.append(chartButton, chatButton, deleteButton);
    card.append(icon, info, actions);
    filesGrid.append(card);
  });
}

async function renderFilesGrid() {
  try {
    if (filesTab === "logs") {
      await renderLogsGrid();
      return;
    }
    const documents = await fetchDocuments();
    filesGrid.replaceChildren();
    if (!documents.length) {
      const empty = document.createElement("div");
      empty.className = "files-empty";
      empty.textContent = "No reports indexed yet. Upload one to get started.";
      filesGrid.append(empty);
      return;
    }
    documents.forEach((doc) => {
      const card = document.createElement("div");
      card.className = "file-card";
      const icon = document.createElement("span");
      icon.className = "file-card-icon";
      icon.innerHTML = DOC_ICON;
      const info = document.createElement("div");
      info.className = "file-card-info";
      const name = document.createElement("div");
      name.className = "file-card-name";
      name.textContent = doc.source_name;
      const status = document.createElement("div");
      status.className = "file-card-status";
      status.textContent = doc.vector_indexed ? "Indexed" : "Indexing…";
      info.append(name, status);
      const chatButton = document.createElement("button");
      chatButton.type = "button";
      chatButton.className = "file-card-chat";
      chatButton.innerHTML = `${CHAT_ICON}<span>Chat</span>`;
      chatButton.disabled = !doc.vector_indexed;
      chatButton.addEventListener("click", () => selectDocument(doc.source_name));
      const deleteButton = document.createElement("button");
      deleteButton.type = "button";
      deleteButton.className = "file-card-delete";
      deleteButton.title = "Delete report";
      deleteButton.setAttribute("aria-label", `Delete ${doc.source_name}`);
      deleteButton.innerHTML = DELETE_ICON;
      deleteButton.addEventListener("click", () => openDeleteModal(doc.source_name));
      const actions = document.createElement("div");
      actions.className = "file-card-actions";
      actions.append(chatButton, deleteButton);
      card.append(icon, info, actions);
      filesGrid.append(card);
    });
  } catch (error) {
    filesGrid.replaceChildren();
    const failed = document.createElement("div");
    failed.className = "files-empty";
    failed.textContent = error.message;
    filesGrid.append(failed);
  }
}

const SUGGESTION_ARROW = '<svg viewBox="0 0 24 24"><path d="M5 12h14m-6-6 6 6-6 6" /></svg>';
const SUGGESTION_ICON = '<svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4V5Z" /></svg>';

// Replaces the generic example questions with ones built from this report's
// own contents (its tables and headings). Keeps the defaults if that fails.
async function loadStarterQuestions(filename) {
  try {
    const response = await fetch(`/api/documents/${encodeURIComponent(filename)}/overview`);
    if (!response.ok) return;
    const overview = await response.json();
    if (filename !== selectedDocument || !overview.starter_questions.length) return;
    const container = document.querySelector("#suggestions");
    container.replaceChildren();
    overview.starter_questions.forEach((question) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "suggestion";
      button.innerHTML = `<span class="suggestion-icon" aria-hidden="true">${SUGGESTION_ICON}</span><span class="suggestion-text"></span><span class="suggestion-arrow" aria-hidden="true">${SUGGESTION_ARROW}</span>`;
      button.querySelector(".suggestion-text").textContent = question;
      button.addEventListener("click", () => sendMessage(question));
      container.append(button);
    });
  } catch (error) {
    // The default example questions stay in place.
  }
}

function selectDocument(filename) {
  selectedDocument = filename;
  sessionStorage.setItem("selectedDocument", filename);
  chatDocNameText.textContent = filename;
  promptInput.placeholder = "Ask about this report…";
  applyProvider();
  chatDocNameText.closest(".chat-doc-pill").title = filename;
  // Restores this report's own chat if one already exists (e.g. the user
  // went back to "All reports" and is now reopening the same report),
  // otherwise starts a fresh one. Never mixes in another report's history.
  loadChatFor(filename);
  messagesElement.replaceChildren();
  renderHistory();
  restoreFromServer(filename);
  warmModel();
  showReferencesPlaceholder(
    searchMode === "smart"
      ? "Ask a question to see its cited pages here."
      : "Reference pages are only shown for Smart Search answers."
  );
  showView("chat");
  updateSendButton();
  promptInput.focus();
  if (/\.las$/i.test(filename)) loadLogStarters(filename);
  else loadStarterQuestions(filename);
}

// Example questions for a well log, built from its own curves and depth range.
function loadLogStarters(filename) {
  const log = (window.wellLogs ? window.wellLogs() : []).find((item) => item.name === filename);
  if (!log) return;
  const mid = Math.round((log.start + log.stop) / 2);
  const first = log.curves[0] || "the first curve";
  const second = log.curves[1] || first;
  const questions = [
    "What curves are in this log?",
    `What is ${first} at ${mid.toLocaleString()} ${log.depth_unit}?`,
    `Where is ${second} highest?`,
    "Any data quality problems in this log?",
  ];
  const container = document.querySelector("#suggestions");
  container.replaceChildren();
  questions.forEach((question) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "suggestion";
    button.innerHTML = `<span class="suggestion-icon" aria-hidden="true">${SUGGESTION_ICON}</span><span class="suggestion-text"></span><span class="suggestion-arrow" aria-hidden="true">${SUGGESTION_ARROW}</span>`;
    button.querySelector(".suggestion-text").textContent = question;
    button.addEventListener("click", () => sendMessage(question));
    container.append(button);
  });
}

function goToFiles() {
  selectedDocument = null;
  sessionStorage.removeItem("selectedDocument");
  showView("files");
  renderFilesGrid();
}

// Parentheses are allowed only as a trailing " (N)" before the extension, as in
// "Report (16).pdf". Allowing them anywhere let the match swallow text before
// the name (e.g. "(27) (Report.pdf" became the filename), giving a 404.
const DOC_NAME_PATTERN = "[\\w.\\-]+(?: [\\w.\\-]+)*(?: \\(\\d+\\))?\\.(?:pdf|docx)";

function extractCitations(text) {
  const citations = new Map();
  const addCitation = (doc, page) => {
    doc = doc && doc.trim();
    if (!doc) return;
    if (!citations.has(doc)) citations.set(doc, new Set());
    const pageNumber = Number(page);
    if (Number.isInteger(pageNumber) && pageNumber >= 1) citations.get(doc).add(pageNumber);
  };
  // "(Report.pdf, p. 12)" or "(Report.pdf, page 12)" — our own deterministic formatters.
  for (const match of text.matchAll(new RegExp(`\\((${DOC_NAME_PATTERN})\\s*,\\s*p(?:age|\\.)?\\s*(\\d+)\\)`, "gi"))) {
    addCitation(match[1], match[2]);
  }
  // "page 12 of "Report.pdf"" — how the model tends to phrase it in prose.
  for (const match of text.matchAll(new RegExp(`p(?:age|\\.)?\\s*(\\d+)\\s+of\\s+["“]?(${DOC_NAME_PATTERN})["”]?`, "gi"))) {
    addCitation(match[2], match[1]);
  }
  if (!citations.size) {
    const docMatch = text.match(new RegExp(DOC_NAME_PATTERN, "i"));
    if (docMatch) addCitation(docMatch[0], null);
  }
  return citations;
}

// Smart Search already repeats its citation on every line it answers with,
// and the Reference Pages panel now shows the same document/page — keeping
// both just duplicates the same fact. Strip the inline "(Doc.pdf, p. 12)"
// from what is displayed in the chat bubble; renderReferences() still reads
// it from the original, unstripped text, so the sidebar panel is unaffected.
function stripCitations(text) {
  return text
    .replace(new RegExp(`\\s*\\((${DOC_NAME_PATTERN})\\s*,\\s*p(?:age|\\.)?\\s*(\\d+)\\)`, "gi"), "")
    .replace(/[ \t]+$/gm, "");
}

function showReferencesPlaceholder(message) {
  referenceContent.replaceChildren();
  const empty = document.createElement("p");
  empty.className = "document-list-empty";
  empty.textContent = message;
  referenceContent.append(empty);
}

function renderReferences(answerText) {
  // Smart Search answers are short, literal excerpts lifted straight from a
  // specific page, so a citation reliably points at real source text. LLM
  // Search answers are the model's own synthesized prose, so a page number
  // in it is the model's claim about where it got something, not a
  // guaranteed quote — showing it as a verifiable reference would overstate
  // what it actually is.
  if (searchMode !== "smart") {
    showReferencesPlaceholder("Reference pages are only shown for Smart Search answers.");
    return;
  }
  const citations = extractCitations(answerText);
  if (!citations.size) {
    showReferencesPlaceholder("No cited pages found in this answer.");
    return;
  }
  referenceContent.replaceChildren();
  citations.forEach((pages, doc) => {
    const block = document.createElement("div");
    block.className = "reference-block";
    const name = document.createElement("div");
    name.className = "reference-doc-name";
    name.textContent = doc;
    block.append(name);
    const sortedPages = [...pages].sort((a, b) => a - b);
    if (sortedPages.length) {
      const list = document.createElement("div");
      list.className = "reference-page-list";
      sortedPages.forEach((page) => {
        const link = document.createElement("a");
        link.className = "reference-page";
        link.href = `/reports/${encodeURIComponent(doc)}#page=${page}`;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = String(page);
        list.append(link);
      });
      block.append(list);
    } else {
      const note = document.createElement("p");
      note.className = "document-list-empty";
      note.textContent = "No page number was cited.";
      block.append(note);
    }
    referenceContent.append(block);
  });
}

function setSearchMode(mode) {
  searchMode = mode;
  sessionStorage.setItem("searchMode", mode);
  modePicker.classList.toggle("mode-smart", mode === "smart");
  // Smart Search never calls a model, so there is nothing to choose.
  providerPicker.hidden = true; // the model picker is not shown
  modePicker.classList.toggle("mode-llm", mode === "llm");
  modePicker.classList.toggle("mode-langchain", mode === "langchain");
  document.querySelectorAll(".mode-picker-icon").forEach((icon) => {
    icon.hidden = !icon.classList.contains(`icon-${mode}`);
  });
  modeMenuItems.forEach((item) => {
    const active = item.dataset.mode === mode;
    item.classList.toggle("active", active);
    item.setAttribute("aria-checked", String(active));
    if (active) modePickerLabel.textContent = item.querySelector("strong").textContent;
  });
  showReferencesPlaceholder(
    mode === "smart"
      ? "Ask a question to see its cited pages here."
      : "Reference pages are only shown for Smart Search answers."
  );
}

// LangChain mode posts to a separate, experimental endpoint instead of the
// production /api/chat - see langchain_variant/ and server.py's
// /api/chat/langchain route. The request/response shape is otherwise the
// same, so nothing else about sendMessage() needs to branch on mode.
const CHAT_ENDPOINTS = { smart: "/api/chat", llm: "/api/chat", langchain: "/api/chat/langchain" };

function openModeMenu() {
  modeMenu.hidden = false;
  modePicker.classList.add("open");
  modePickerButton.setAttribute("aria-expanded", "true");
}

function closeModeMenu() {
  modeMenu.hidden = true;
  modePicker.classList.remove("open");
  modePickerButton.setAttribute("aria-expanded", "false");
}

function saveHistory() {
  if (!selectedDocument) return;
  chatsByDocument[selectedDocument] = { chatId, history };
  persistChats();
  scheduleServerSave();
}

function addMessage(role, content, className = "", meta = null) {
  const message = document.createElement("article");
  message.className = `message ${role} ${className}`.trim();
  const avatar = document.createElement("span");
  avatar.className = "message-avatar";
  if (role === "assistant") avatar.classList.add("brand-avatar");
  else avatar.textContent = "YOU";
  const wrap = document.createElement("div");
  wrap.className = "message-content";
  const body = document.createElement("div");
  body.className = "message-body";
  const isAnswer = role === "assistant" && className !== "error-message";
  if (isAnswer) renderAnswerBody(body, content);
  else body.textContent = content;
  wrap.append(body);
  if (isAnswer && meta) addAnswerExtras(wrap, meta);
  if (role === "assistant" && className !== "error-message") {
    const actions = document.createElement("div");
    actions.className = "message-actions";
    const copyButton = document.createElement("button");
    copyButton.type = "button";
    copyButton.className = "copy-button";
    copyButton.title = "Copy response";
    copyButton.innerHTML = COPY_ICON;
    copyButton.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(content);
        copyButton.classList.add("copied");
        copyButton.innerHTML = CHECK_ICON;
        window.setTimeout(() => {
          copyButton.classList.remove("copied");
          copyButton.innerHTML = COPY_ICON;
        }, 1400);
      } catch (error) {
        // Clipboard access can fail (e.g. insecure context); no need to surface it.
      }
    });
    actions.append(copyButton);
    wrap.append(actions);
  }
  message.append(avatar, wrap);
  messagesElement.append(message);
  message.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return message;
}

function addThinkingIndicator() {
  const message = document.createElement("article");
  message.className = "message assistant loading";
  const avatar = document.createElement("span");
  avatar.className = "message-avatar";
  avatar.classList.add("brand-avatar");
  const wrap = document.createElement("div");
  wrap.className = "message-content";
  const dots = document.createElement("div");
  dots.className = "typing-dots";
  dots.innerHTML = "<span></span><span></span><span></span>";
  wrap.append(dots);
  message.append(avatar, wrap);
  messagesElement.append(message);
  message.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return message;
}

// The stages a question moves through, in order. The server reports which one
// it is on; anything it never reports (e.g. no re-ranking for an exact table
// lookup) is simply shown as done once a later stage starts.
const PROGRESS_STEPS = [
  ["reading", "Reading documents"],
  ["searching", "Searching knowledge base"],
  ["reranking", "Re-ranking context for accuracy"],
  ["streaming", "Streaming the response"],
];

function createProgressTracker() {
  const message = document.createElement("article");
  message.className = "message assistant loading";
  const avatar = document.createElement("span");
  avatar.className = "message-avatar";
  avatar.classList.add("brand-avatar");
  const wrap = document.createElement("div");
  wrap.className = "message-content";
  const list = document.createElement("ul");
  list.className = "progress-steps";
  const body = document.createElement("div");
  body.className = "message-body";
  wrap.append(list, body);
  message.append(avatar, wrap);
  messagesElement.append(message);
  message.scrollIntoView({ behavior: "smooth", block: "nearest" });

  // Steps are real: each one is something the agent just did (reading, looking up a table, picking passages...).
  const steps = [];
  const labels = Object.fromEntries(PROGRESS_STEPS);
  function finishCurrent() {
    const active = list.querySelector(".progress-step.active");
    if (active) active.className = "progress-step done";
  }
  function addStep(text) {
    if (!text || steps[steps.length - 1] === text) return;
    finishCurrent();
    steps.push(text);
    const item = document.createElement("li");
    item.className = "progress-step active";
    item.innerHTML = '<span class="step-icon"></span><span class="step-label"></span>';
    item.querySelector(".step-label").textContent = text;
    list.append(item);
    message.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  function setStage(stage, detail) {
    // Once the answer starts, the steps have done their job: only the answer stays on screen
    // (the steps are kept in the answer's "How I found this" panel).
    if (stage === "streaming") {
      finishCurrent();
      list.remove();
      return;
    }
    if (stage === "step") addStep(detail);
    else if (labels[stage]) addStep(detail || labels[stage]);
  }
  function complete() {
    finishCurrent();
    list.classList.add("finished");
  }
  return { message, list, body, setStage, complete, steps };
}

// Reads the server-sent events from /api/chat/stream and calls onEvent for each.
async function readEventStream(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary;
    while ((boundary = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const line = raw.split("\n").find((l) => l.startsWith("data: "));
      if (line) onEvent(JSON.parse(line.slice(6)));
    }
  }
}

// A fast hosted model can return a whole answer in one chunk. This queues
// incoming text and types it out at a steady pace so it still reads as live
// streaming; it speeds up if the queue grows so it never lags far behind.
function createTypewriter(element, onProgress) {
  let queue = "";
  let timer = null;
  let waiting = [];
  function tick() {
    if (!queue) {
      window.clearInterval(timer);
      timer = null;
      waiting.forEach((resolve) => resolve());
      waiting = [];
      return;
    }
    const count = Math.max(2, Math.ceil(queue.length / 45));
    element.textContent += queue.slice(0, count);
    queue = queue.slice(count);
    onProgress();
  }
  return {
    push(text) {
      queue += text;
      if (!timer) timer = window.setInterval(tick, 22);
    },
    flush() {
      return queue ? new Promise((resolve) => waiting.push(resolve)) : Promise.resolve();
    },
  };
}

// Smart Search never calls the language model, so its finished answer is
// revealed word by word instead (capped at about two seconds however long).
async function revealWords(body, text) {
  const pieces = text.split(/(\s+)/);
  const perTick = Math.max(1, Math.ceil(pieces.length / 60));
  for (let i = 0; i < pieces.length; i += perTick) {
    body.textContent += pieces.slice(i, i + perTick).join("");
    await new Promise((resolve) => window.setTimeout(resolve, 30));
  }
}


// ---------------------------------------------------------------------------
// Clickable page citations, source viewer, confidence badge, table export
// ---------------------------------------------------------------------------

const PAGE_LIST = "(\\d+(?:\\s*(?:,|and|&)\\s*\\d+)*)";
const CITATION_PATTERNS = [
  // "(Report.pdf, p. 12)" / "(Report.pdf, p. 2, 3)" - our own formatters.
  { kind: "paren", regex: () => new RegExp(`\\((${DOC_NAME_PATTERN})\\s*,\\s*(?:pages?|pp?\\.)\\s*${PAGE_LIST}\\)`, "gi") },
  // 'page 12 of "Report.pdf"' - how the model often phrases it.
  { kind: "of", regex: () => new RegExp(`\\b(?:page|p\\.)\\s*(\\d+)\\s+of\\s+["“]?(${DOC_NAME_PATTERN})["”]?`, "gi") },
  // Bare "page 12" / "p. 12" - the chat is scoped to one report.
  { kind: "bare", regex: () => /\b(?:page|p\.)\s*(\d+)\b/gi },
];

function findCitations(text) {
  const found = [];
  CITATION_PATTERNS.forEach(({ kind, regex }) => {
    for (const match of text.matchAll(regex())) {
      const start = match.index;
      const end = start + match[0].length;
      if (found.some((f) => start < f.end && end > f.start)) continue; // already covered
      let doc = selectedDocument;
      let pages;
      if (kind === "paren") { doc = match[1].trim(); pages = match[2].match(/\d+/g); }
      else if (kind === "of") { doc = match[2].trim(); pages = [match[1]]; }
      else pages = [match[1]];
      found.push({ kind, start, end, doc, pages: pages.map(Number), raw: match[0] });
    }
  });
  return found.sort((a, b) => a.start - b.start);
}

// The line of the answer a citation sits on: that line's words are what get
// highlighted on the cited page.
function lineAround(text, index) {
  const from = text.lastIndexOf("\n", index) + 1;
  let to = text.indexOf("\n", index);
  if (to < 0) to = text.length;
  return text.slice(from, to);
}

function makeCiteChip(label, doc, page, context) {
  const chip = document.createElement("button");
  chip.type = "button";
  chip.className = "cite-chip";
  chip.textContent = label;
  chip.title = `Open ${doc}, page ${page}`;
  chip.addEventListener("click", () => openSourceViewer(doc, page, context));
  return chip;
}

function renderAnswerBody(body, text) {
  body.textContent = "";
  const citations = findCitations(text);
  let cursor = 0;
  citations.forEach((citation) => {
    if (citation.start > cursor) body.append(text.slice(cursor, citation.start));
    const context = lineAround(text, citation.start)
      .replace(new RegExp(`\\((${DOC_NAME_PATTERN})\\s*,\\s*(?:pages?|pp?\\.)\\s*${PAGE_LIST}\\)`, "gi"), " ");
    if (citation.kind === "paren") {
      citation.pages.forEach((page, i) => {
        if (i) body.append(" ");
        body.append(makeCiteChip(`p. ${page}`, citation.doc, page, context));
      });
    } else {
      body.append(makeCiteChip(citation.raw, citation.doc, citation.pages[0], context));
    }
    cursor = citation.end;
  });
  if (cursor < text.length) body.append(text.slice(cursor));
}

// --- Source viewer (pdf.js) -------------------------------------------------

const sourceModal = document.querySelector("#source-modal");
const sourceTitle = document.querySelector("#source-title");
const sourcePageLabel = document.querySelector("#source-page-label");
const sourceNote = document.querySelector("#source-note");
const sourceStage = document.querySelector("#source-stage");
const sourceCanvas = document.querySelector("#pdf-canvas");
const sourceTextLayer = document.querySelector("#pdf-text-layer");
const sourceOpenTab = document.querySelector("#source-open-tab");
const sourcePrev = document.querySelector("#source-prev");
const sourceNext = document.querySelector("#source-next");

if (window.pdfjsLib) pdfjsLib.GlobalWorkerOptions.workerSrc = "/vendor/pdf.worker.min.js";

const pdfCache = new Map();
let viewerState = { doc: null, page: 1, total: 0, context: "", token: 0 };

function normalizeForMatch(value) {
  return (value || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
}

// Finds the stretch of consecutive text items on the page that best matches
// the answer line (e.g. one table row) and returns those items. Matching a
// run - not every word anywhere - keeps repeated words like "Production
// Tubing" in other rows from lighting up.
function findBestRun(items, context) {
  const target = normalizeForMatch(context);
  if (!target) return [];
  // A model paraphrases prose ("During the cementing" vs the page's "During
  // cementing"), so a line of page text also counts when most of its words
  // appear in the answer, not only when it is quoted exactly.
  const wordsOf = (value) => (value.toLowerCase().match(/[a-z0-9]+/g) || []).filter((w) => w.length >= 4 || /\d/.test(w));
  const contextWords = new Set(wordsOf(context));
  const matches = items.map(({ text }) => {
    const n = normalizeForMatch(text);
    if (n.length >= 3 && target.includes(n)) return n.length;
    const words = wordsOf(text);
    if (words.length >= 3 && words.filter((w) => contextWords.has(w)).length / words.length >= 0.7) return n.length;
    return 0;
  });
  let best = { score: 0, from: 0, to: -1 };
  for (let i = 0; i < items.length; i += 1) {
    if (!matches[i]) continue;
    let score = 0;
    let end = i;
    let gap = 0;
    for (let j = i; j < items.length && gap <= 1; j += 1) {
      if (matches[j]) { score += matches[j]; end = j; gap = 0; }
      else gap += 1;
    }
    if (score > best.score) best = { score, from: i, to: end };
  }
  if (best.score < 6) return [];
  const run = [];
  for (let i = best.from; i <= best.to; i += 1) if (matches[i]) run.push(items[i]);
  return run;
}

async function loadPdf(doc) {
  if (!pdfCache.has(doc)) {
    pdfCache.set(doc, pdfjsLib.getDocument(`/reports/${encodeURIComponent(doc)}`).promise);
  }
  try {
    return await pdfCache.get(doc);
  } catch (error) {
    pdfCache.delete(doc);
    throw error;
  }
}

async function renderSourcePage() {
  const { doc, page, context } = viewerState;
  const token = ++viewerState.token;
  sourceNote.hidden = true;
  sourcePageLabel.textContent = `Page ${page}${viewerState.total ? ` / ${viewerState.total}` : ""}`;
  sourcePrev.disabled = page <= 1;
  sourceNext.disabled = viewerState.total ? page >= viewerState.total : false;
  try {
    const pdf = await loadPdf(doc);
    if (token !== viewerState.token) return;
    viewerState.total = pdf.numPages;
    const safePage = Math.min(Math.max(1, page), pdf.numPages);
    viewerState.page = safePage;
    sourcePageLabel.textContent = `Page ${safePage} / ${pdf.numPages}`;
    sourcePrev.disabled = safePage <= 1;
    sourceNext.disabled = safePage >= pdf.numPages;
    sourceOpenTab.href = `/reports/${encodeURIComponent(doc)}#page=${safePage}`;
    const pdfPage = await pdf.getPage(safePage);
    if (token !== viewerState.token) return;
    const base = pdfPage.getViewport({ scale: 1 });
    const available = Math.max(300, sourceStage.clientWidth - 24);
    const viewport = pdfPage.getViewport({ scale: Math.min(2, available / base.width) });
    const ratio = window.devicePixelRatio || 1;
    sourceCanvas.width = Math.floor(viewport.width * ratio);
    sourceCanvas.height = Math.floor(viewport.height * ratio);
    sourceCanvas.style.width = `${Math.floor(viewport.width)}px`;
    sourceCanvas.style.height = `${Math.floor(viewport.height)}px`;
    sourceTextLayer.replaceChildren();
    sourceTextLayer.style.width = sourceCanvas.style.width;
    sourceTextLayer.style.height = sourceCanvas.style.height;
    sourceTextLayer.style.setProperty("--scale-factor", String(viewport.scale));
    await pdfPage.render({
      canvasContext: sourceCanvas.getContext("2d"),
      viewport,
      transform: ratio === 1 ? null : [ratio, 0, 0, ratio, 0, 0],
    }).promise;
    if (token !== viewerState.token) return;

    const textContent = await pdfPage.getTextContent();
    if (token !== viewerState.token) return;
    const divs = [];
    await pdfjsLib.renderTextLayer({
      textContentSource: textContent, container: sourceTextLayer, viewport, textDivs: divs,
    }).promise;
    const items = divs.map((div) => ({ text: div.textContent, div }));
    if (!items.some(({ text }) => text.trim())) {
      sourceNote.textContent = "This page is a scanned image, so the matching text can't be highlighted here — the cited page is shown as-is.";
      sourceNote.hidden = false;
      return;
    }
    const run = findBestRun(items, context);
    run.forEach(({ div }) => div.classList.add("hl"));
    if (run.length) {
      run[0].div.scrollIntoView({ block: "center", behavior: "smooth" });
    } else if (context) {
      sourceNote.textContent = "This is the cited page. The answer's wording didn't match the page text closely enough to highlight.";
      sourceNote.hidden = false;
    }
  } catch (error) {
    if (token !== viewerState.token) return;
    sourceNote.textContent = `Could not open this page: ${error.message || error}`;
    sourceNote.hidden = false;
  }
}

function openSourceViewer(doc, page, context = "") {
  if (!/\.pdf$/i.test(doc) || !window.pdfjsLib) {
    // Word reports can't be rendered page-by-page in the browser.
    window.open(`/reports/${encodeURIComponent(doc)}`, "_blank", "noopener");
    return;
  }
  viewerState = { doc, page: Number(page) || 1, total: 0, context, token: viewerState.token };
  sourceTitle.textContent = doc;
  sourceModal.hidden = false;
  renderSourcePage();
}

function closeSourceViewer() {
  sourceModal.hidden = true;
  viewerState.token += 1;
}

function stepSourcePage(delta) {
  viewerState.page += delta;
  viewerState.context = ""; // the highlight belongs to the cited page only
  renderSourcePage();
}

sourcePrev.addEventListener("click", () => stepSourcePage(-1));
sourceNext.addEventListener("click", () => stepSourcePage(1));
document.querySelector("#close-source").addEventListener("click", closeSourceViewer);
sourceModal.addEventListener("click", (event) => {
  if (event.target === sourceModal) closeSourceViewer();
});
document.addEventListener("keydown", (event) => {
  if (sourceModal.hidden) return;
  if (event.key === "Escape") closeSourceViewer();
  else if (event.key === "ArrowLeft" && !sourcePrev.disabled) stepSourcePage(-1);
  else if (event.key === "ArrowRight" && !sourceNext.disabled) stepSourcePage(1);
});

// --- Confidence badge and table export --------------------------------------

function downloadBlob(blob, filename) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 4000);
}

function safeFilename(title) {
  return (title || "results").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "") || "results";
}

function tableToCsv(table) {
  const quote = (value) => {
    const text = value === null || value === undefined ? "" : String(value);
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  const lines = [table.columns, ...table.rows].map((row) => row.map(quote).join(","));
  // The BOM makes Excel read the file as UTF-8.
  return `﻿${lines.join("\r\n")}`;
}

// Set to true to show the High/Medium/Low confidence badge under answers.
const SHOW_CONFIDENCE = false;
function addAnswerExtras(wrap, meta) {
  const bar = document.createElement("div");
  bar.className = "answer-meta";
  if (SHOW_CONFIDENCE && meta.confidence) {
    const level = meta.confidence.level;
    const badge = document.createElement("span");
    badge.className = `confidence-badge ${level}`;
    badge.textContent = `${level.charAt(0).toUpperCase()}${level.slice(1)} confidence`;
    badge.title = meta.confidence.reason;
    const reason = document.createElement("span");
    reason.className = "confidence-reason";
    reason.textContent = meta.confidence.reason;
    bar.append(badge, reason);
  }
  if (meta.notice) {
    const note = document.createElement("span");
    note.className = "answer-time";
    note.textContent = meta.notice;
    bar.append(note);
  }
  if (typeof meta.elapsed === "number") {
    const time = document.createElement("span");
    time.className = "answer-time";
    time.textContent = `Answered in ${meta.elapsed < 10 ? meta.elapsed.toFixed(1) : Math.round(meta.elapsed)}s`;
    bar.append(time);
  }
  const table = meta.table;
  if (table && table.rows && table.rows.length) {
    const exportBar = document.createElement("span");
    exportBar.className = "export-bar";
    const excel = document.createElement("button");
    excel.type = "button";
    excel.className = "export-button";
    excel.textContent = `Download Excel (${table.rows.length} rows)`;
    excel.addEventListener("click", async () => {
      excel.disabled = true;
      try {
        const response = await fetch("/api/export/xlsx", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(table),
        });
        if (!response.ok) throw new Error("Export failed");
        downloadBlob(await response.blob(), `${safeFilename(table.title)}.xlsx`);
      } catch (error) {
        excel.textContent = "Excel export failed";
      } finally {
        excel.disabled = false;
      }
    });
    const csv = document.createElement("button");
    csv.type = "button";
    csv.className = "export-button";
    csv.textContent = "CSV";
    csv.addEventListener("click", () => {
      downloadBlob(new Blob([tableToCsv(table)], { type: "text/csv;charset=utf-8" }), `${safeFilename(table.title)}.csv`);
    });
    exportBar.append(excel, csv);
    bar.append(exportBar);
  }
  if (bar.childElementCount) wrap.append(bar);
  if (meta.anomalies && meta.anomalies.length) wrap.append(buildAnomalyWarning(meta.anomalies));
  if (meta.graphPath && meta.graphPath.length) {
    const path = document.createElement("div");
    path.className = "graph-path";
    path.title = "The LangGraph nodes this question went through";
    meta.graphPath.forEach((node, i) => {
      if (i) path.append(Object.assign(document.createElement("span"), { className: "graph-arrow", textContent: "\u2192" }));
      path.append(Object.assign(document.createElement("span"), { className: "graph-node", textContent: node }));
    });
    const view = document.createElement("button");
    view.type = "button";
    view.className = "graph-view";
    view.textContent = "View graph";
    view.addEventListener("click", () => window.openGraphView && window.openGraphView(meta.graphPath));
    path.append(view);
    wrap.append(path);
  }
  if (meta.trace || (meta.steps && meta.steps.length)) wrap.append(buildTracePanel(meta.trace || {}, meta.steps));
  if (meta.followups && meta.followups.length) {
    // Only the newest answer offers follow-ups; drop the previous set.
    messagesElement.querySelectorAll(".followups").forEach((el) => el.remove());
    const row = document.createElement("div");
    row.className = "followups";
    const label = document.createElement("span");
    label.className = "followups-label";
    label.textContent = "Ask next";
    row.append(label);
    meta.followups.forEach((question) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "followup";
      button.textContent = question;
      button.addEventListener("click", () => sendMessage(question));
      row.append(button);
    });
    wrap.append(row);
  }
}

// Tells the user when the answer came from a different backend than they chose
// (e.g. Gemini was unreachable and the local model stepped in).
function providerNotice(used) {
  if (!used || used === "code" || used === "langchain" || !provider || used === provider || !providerInfo) return null; // "code" = computed, no model involved
  const label = (id) => (providerInfo.providers.find((p) => p.id === id) || {}).label || id;
  return `Answered by ${label(used)} (${label(provider)} was unavailable)`;
}

// Rows in the answer that break a hard data rule (e.g. base shallower than top).
function buildAnomalyWarning(items) {
  const box = document.createElement("div");
  box.className = "anomaly-warning";
  const title = document.createElement("strong");
  title.textContent = items.length === 1 ? "Possible data issue in this answer" : `${items.length} possible data issues in this answer`;
  box.append(title);
  items.forEach((item) => {
    const line = document.createElement("div");
    line.className = "anomaly-line";
    const where = [item.section, item.record_name].filter(Boolean).join(" - ");
    line.append(document.createTextNode(`${where ? where + ": " : ""}${item.message} `));
    if (item.source_document && item.page_number) {
      line.append(makeCiteChip(`p. ${item.page_number}`, item.source_document, item.page_number, item.record_name || ""));
    }
    box.append(line);
  });
  const hint = document.createElement("div");
  hint.className = "anomaly-hint";
  hint.textContent = "Check the source page: the report itself may be wrong, or the table was misread.";
  box.append(hint);
  return box;
}

function matchStrength(score) {
  if (score === null || score === undefined) return null;
  if (score >= 5) return ["strong", "Strong match"];
  if (score >= 0) return ["partial", "Partial match"];
  return ["weak", "Weak match"];
}

// "Show how I got this": what the answer was built from, so it can be checked.
function buildTracePanel(trace, steps) {
  const details = document.createElement("details");
  details.className = "trace";
  const summary = document.createElement("summary");
  summary.textContent = "How I found this";
  const body = document.createElement("div");
  body.className = "trace-body";
  const row = (label, value) => {
    const line = document.createElement("div");
    line.className = "trace-row";
    const strong = document.createElement("strong");
    strong.textContent = `${label}: `;
    line.append(strong, document.createTextNode(value));
    body.append(line);
  };
  if (steps && steps.length) {
    const timeline = document.createElement("ol");
    timeline.className = "trace-steps";
    steps.forEach((text) => { const li = document.createElement("li"); li.textContent = text; timeline.append(li); });
    body.append(timeline);
  }
  if (trace.method) row("Method", trace.method);
  if (trace.tools && trace.tools.length) row("Tools used", trace.tools.join(", "));
  if (trace.table) {
    const t = trace.table;
    const total = t.total_rows ? ` of ${t.total_rows}` : "";
    row("Table", `${t.section} - ${t.matched_rows}${total} rows matched${t.filters ? ` (${t.filters})` : ""}`);
  }
  (trace.passages || []).forEach((passage) => {
    const item = document.createElement("div");
    item.className = "trace-passage";
    const head = document.createElement("div");
    head.className = "trace-passage-head";
    const strength = matchStrength(passage.score);
    if (strength) {
      const pill = document.createElement("span");
      pill.className = `match-pill ${strength[0]}`;
      pill.textContent = strength[1];
      pill.title = `Relevance score ${passage.score}`;
      head.append(pill);
    }
    if (passage.document && passage.page) {
      head.append(makeCiteChip(`p. ${passage.page}`, passage.document, passage.page, passage.snippet));
    }
    if (passage.section && passage.section !== "Unclassified") {
      const section = document.createElement("span");
      section.textContent = passage.section;
      head.append(section);
    }
    const snippet = document.createElement("div");
    snippet.className = "trace-snippet";
    snippet.textContent = `"${passage.snippet}"`;
    item.append(head, snippet);
    body.append(item);
  });
  details.append(summary, body);
  return details;
}

// Raw server/Ollama failures are not something to show in a demo.
function friendlyError(message) {
  const text = (message || "").toLowerCase();
  if (/failed to fetch|networkerror|load failed/.test(text)) {
    return "Can't reach the app server. Check that it is still running, then try again.";
  }
  if (/ollama|connection|refused|urlopen|timed out|timeout|could not complete the agent|unexpected error/.test(text)) {
    return "The language model isn't responding right now. Make sure Ollama is running, then try again.";
  }
  return message || "Something went wrong. Please try again.";
}

function addDownload(message, attachment) {
  const blob = new Blob([attachment.content], { type: attachment.media_type || "application/json" });
  const link = document.createElement("a");
  link.className = "download-link";
  link.href = URL.createObjectURL(blob);
  link.download = attachment.filename || "well-data.json";
  link.textContent = "Download complete JSON";
  message.querySelector(".message-content").append(link);
}

function renderHistory() {
  welcome.hidden = history.length > 0;
  history.forEach(({ role, content, meta }) => {
    addMessage(role, content, "", role === "assistant" ? meta : null);
  });
}

function updateSendButton() {
  sendButton.disabled = busy || !promptInput.value.trim();
}

async function sendMessage(text) {
  if (busy || !text.trim() || !selectedDocument) return;

  history.push({ role: "user", content: text });
  saveHistory();
  addMessage("user", text);
  welcome.hidden = true;
  promptInput.value = "";
  promptInput.style.height = "auto";
  busy = true;
  updateSendButton();
  const useStream = true;
  const tracker = useStream ? createProgressTracker() : null;
  const typer = tracker ? createTypewriter(tracker.body, () => {
    tracker.message.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }) : null;
  const pending = tracker ? tracker.message : addThinkingIndicator();

  try {
    const response = await fetch(useStream ? "/api/chat/stream" : (CHAT_ENDPOINTS[searchMode] || "/api/chat"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // server.py's ChatRequest.mode only accepts "smart"/"llm" - the
      // /api/chat/langchain route takes the same request model but ignores
      // this field, so send a harmless placeholder for the langchain mode
      // rather than a value that would fail request validation outright.
      // source_document pins this request to the one report selected in
      // the files view - agent/planning.py forces every tool call to that
      // report and never "all documents", so this chat cannot pull in
      // another report's content no matter what is typed.
      body: JSON.stringify({
        chat_id: chatId, messages: history.map(({ role, content }) => ({ role, content })),
        mode: searchMode === "langchain" ? "llm" : searchMode,
        source_document: selectedDocument,
        provider: searchMode === "smart" ? null : provider,
        engine: searchMode === "langchain" ? "langgraph" : "standard",
      }),
    });
    let result;
    if (useStream) {
      if (!response.ok) {
        const failure = await response.json().catch(() => ({}));
        throw new Error(failure.error || failure.detail || "The chat request failed.");
      }
      await readEventStream(response, (event) => {
        if (event.type === "stage") tracker.setStage(event.stage, event.detail);
        else if (event.type === "token") {
          typer.push(event.text);
        } else if (event.type === "error") throw new Error(event.error);
        else if (event.type === "done") result = event;
      });
      if (!result) throw new Error("The chat stream ended without an answer.");
      await typer.flush();
      if (!result.streamed && typeof result.message === "string") {
        tracker.setStage("streaming", "Writing the answer");
        const text = stripCitations(result.message);
        await revealWords(tracker.body, text);
      }
      tracker.complete();
    } else {
      result = await response.json();
      if (!response.ok) throw new Error(result.error || result.detail || "The chat request failed.");
    }
    if (result.chat_id !== chatId || typeof result.message !== "string") {
      throw new Error("The chat API returned an invalid response.");
    }
    const meta = {
      elapsed: typeof result.elapsed_seconds === "number" ? result.elapsed_seconds : null,
      trace: result.trace || null,
      steps: tracker && tracker.steps.length ? tracker.steps.slice(0, 12) : null,
      followups: result.followups || [],
      notice: providerNotice(result.provider_used),
      anomalies: result.anomalies || [],
      confidence: result.confidence || null,
      graphPath: result.graph_path || null,
      // Keep the saved chat small: very large tables are not stored for reload.
      table: result.table && result.table.rows.length <= 200 ? result.table : null,
    };
    history.push({ role: "assistant", content: result.message, mode: searchMode, meta });
    saveHistory();
    pending.remove();
    const assistantMessage = addMessage("assistant", result.message, "", {
      ...meta, table: result.table || null,
    });
    if (result.download) addDownload(assistantMessage, result.download);
    renderReferences(result.message);
  } catch (error) {
    pending.remove();
    addMessage("assistant", friendlyError(error.message), "error-message");
  } finally {
    busy = false;
    updateSendButton();
    promptInput.focus();
  }
}

function newChat() {
  if (busy || !selectedDocument) return;
  chatId = crypto.randomUUID();
  history = [];
  saveHistory();
  messagesElement.replaceChildren();
  welcome.hidden = false;
  promptInput.value = "";
  updateSendButton();
  promptInput.focus();
  showReferencesPlaceholder(
    searchMode === "smart"
      ? "Ask a question to see its cited pages here."
      : "Reference pages are only shown for Smart Search answers."
  );
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage(promptInput.value);
});
promptInput.addEventListener("input", () => {
  promptInput.style.height = "auto";
  promptInput.style.height = `${Math.min(promptInput.scrollHeight, 150)}px`;
  updateSendButton();
});
promptInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});
document.querySelectorAll(".suggestion").forEach((button) => {
  button.addEventListener("click", () => sendMessage(button.dataset.prompt));
});
document.querySelector("#new-chat").addEventListener("click", newChat);
document.querySelector("#clear-chat").addEventListener("click", newChat);
backToFilesButton.addEventListener("click", goToFiles);
modePickerButton.addEventListener("click", () => {
  if (modeMenu.hidden) openModeMenu();
  else closeModeMenu();
});
modeMenuItems.forEach((item) => {
  item.addEventListener("click", () => {
    setSearchMode(item.dataset.mode);
    closeModeMenu();
  });
});
document.addEventListener("click", (event) => {
  if (!modePicker.contains(event.target)) closeModeMenu();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    closeModeMenu();
    if (!uploadModal.hidden) closeUploadModal();
    if (!deleteModal.hidden) closeDeleteModal();
  }
});

openUploadButton.addEventListener("click", openUploadModal);
closeUploadButton.addEventListener("click", closeUploadModal);
uploadModal.addEventListener("click", (event) => {
  if (event.target === uploadModal) closeUploadModal();
});

closeDeleteButton.addEventListener("click", closeDeleteModal);
cancelDeleteButton.addEventListener("click", closeDeleteModal);
deleteModal.addEventListener("click", (event) => {
  if (event.target === deleteModal) closeDeleteModal();
});
confirmDeleteButton.addEventListener("click", async () => {
  if (!pendingDeleteName) return;
  const filename = pendingDeleteName;
  confirmDeleteButton.disabled = true;
  deleteStatus.textContent = "Deleting…";
  try {
    const url = pendingDeleteIsLog ? `/api/logs/${encodeURIComponent(filename)}` : `/api/documents/${encodeURIComponent(filename)}`;
    const response = await fetch(url, { method: "DELETE" });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.detail || "It could not be deleted.");
    if (pendingDeleteIsLog && window.refreshWellLogs) window.refreshWellLogs();
    forgetDocument(filename);
    pendingDeleteName = null;
    deleteModal.hidden = true;
    await renderFilesGrid();
  } catch (error) {
    deleteStatus.textContent = error.message;
  } finally {
    confirmDeleteButton.disabled = false;
  }
});

documentInput.addEventListener("change", () => {
  const file = documentInput.files[0];
  filePickerLabel.textContent = file ? file.name : "Choose a PDF, DOCX or LAS log";
});

uploadButton.addEventListener("click", async () => {
  const file = documentInput.files[0];
  if (!file) {
    uploadStatus.textContent = "Choose a PDF, DOCX or LAS file first.";
    return;
  }
  const body = new FormData();
  body.append("file", file);
  if (/\.las$/i.test(file.name)) {
    // A LAS well log is saved as a log (no indexing); ask about it in the chat or chart it from the Logs button.
    uploadButton.disabled = true;
    uploadStatus.textContent = "Saving the well log…";
    try {
      const response = await fetch("/api/logs", { method: "POST", body });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || "The log could not be saved.");
      uploadStatus.textContent = `${result.name}: saved (${result.well || "unnamed well"}, ${Math.round(result.start).toLocaleString()}-${Math.round(result.stop).toLocaleString()} ${result.depth_unit}). Ask about it in the chat, or open the Logs button to chart it.`;
      documentInput.value = "";
      filePickerLabel.textContent = "Choose a PDF, DOCX or LAS log";
      if (window.refreshWellLogs) window.refreshWellLogs();
      setFilesTab("logs");
    } catch (error) {
      uploadStatus.textContent = error.message;
    } finally {
      uploadButton.disabled = false;
    }
    return;
  }
  uploadButton.disabled = true;
  uploadInProgress = true;
  closeUploadButton.disabled = true;
  uploadModal.classList.add("locked");
  uploadProgress.hidden = false;
  uploadProgress.value = 0;
  uploadStatus.textContent = "Uploading and indexing locally…";
  try {
    const response = await fetch("/api/documents/jobs", { method: "POST", body });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "The report could not be indexed.");
    const jobId = result.indexing.job_id;
    let job = result.indexing;
    while (job.status === "queued" || job.status === "running") {
      uploadProgress.value = job.percent || 0;
      uploadStatus.textContent = `${result.source_document}: ${job.percent || 0}% - ${job.stage}${job.detail ? ` (${job.detail})` : ""}`;
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
      const statusResponse = await fetch(`/api/documents/jobs/${encodeURIComponent(jobId)}`);
      const statusResult = await statusResponse.json();
      if (!statusResponse.ok) throw new Error(statusResult.detail || "Indexing status is unavailable.");
      job = statusResult;
    }
    uploadProgress.value = job.percent || 0;
    if (job.status === "failed") throw new Error(`${job.stage}: ${job.error || job.detail}`);
    uploadStatus.textContent = `${result.source_document}: indexed (${job.detail || "complete"}).`;
    documentInput.value = "";
    filePickerLabel.textContent = "Choose a PDF, DOCX or LAS log";
    await renderFilesGrid();
    uploadInProgress = false;
    uploadProgress.hidden = true;
    await showUploadSummary(result.source_document);
  } catch (error) {
    uploadStatus.textContent = error.message;
  } finally {
    uploadInProgress = false;
    uploadButton.disabled = false;
    closeUploadButton.disabled = false;
    uploadModal.classList.remove("locked");
  }
});

function applyProvider() {
  if (!providerInfo) return;
  const chosen = providerInfo.providers.find((p) => p.id === provider) || providerInfo.providers[0];
  providerPicker.classList.toggle("provider-gemini", chosen.id === "gemini");
  providerPicker.classList.toggle("provider-ollama", chosen.id === "ollama");
  providerLabel.textContent = chosen.id === "gemini" ? "Gemini" : "Ollama";
  providerItems.forEach((item) => {
    const active = item.dataset.provider === chosen.id;
    item.classList.toggle("active", active);
    item.setAttribute("aria-checked", String(active));
    const info = providerInfo.providers.find((p) => p.id === item.dataset.provider);
    item.disabled = !info.available;
    if (!info.available) item.title = "No Gemini key is configured on the server.";
  });
  document.querySelectorAll(".topbar-model-name").forEach((el) => { el.textContent = chosen.model; });
  document.querySelector("#provider-label").textContent = `Answers by ${chosen.label}`;
  document.querySelector("#welcome-copy").textContent = chosen.local
    ? "Ask anything about this report. Everything runs locally on this device."
    : `Ask anything about this report. Reports are indexed on this device; answers are written by ${chosen.label}.`;
}

function setProvider(id) {
  provider = id;
  sessionStorage.setItem("provider", id);
  applyProvider();
}

providerButton.addEventListener("click", () => {
  const open = providerMenu.hidden;
  providerMenu.hidden = !open;
  providerPicker.classList.toggle("open", open);
  providerButton.setAttribute("aria-expanded", String(open));
});
providerItems.forEach((item) => {
  item.addEventListener("click", () => {
    setProvider(item.dataset.provider);
    providerMenu.hidden = true;
    providerPicker.classList.remove("open");
  });
});
document.addEventListener("click", (event) => {
  if (!providerPicker.contains(event.target)) {
    providerMenu.hidden = true;
    providerPicker.classList.remove("open");
  }
});

async function loadModelName() {
  try {
    const response = await fetch("/health");
    const result = await response.json();
    if (response.ok && result.providers) {
      providerInfo = result;
      const saved = providerInfo.providers.find((p) => p.id === provider);
      if (!saved || !saved.available) provider = result.default;
      applyProvider();
    }
  } catch (error) {
    // Keep the placeholder labels if the health check is unavailable.
  }
}

document.querySelectorAll(".theme-toggle").forEach((button) => {
  button.addEventListener("click", () => {
    const light = document.documentElement.getAttribute("data-theme") !== "light";
    if (light) document.documentElement.setAttribute("data-theme", "light");
    else document.documentElement.removeAttribute("data-theme");
    try { localStorage.setItem("theme", light ? "light" : "dark"); } catch (error) { /* not persisted */ }
  });
});

// --- Saved chats -------------------------------------------------------------
// Chats are also saved on the server (SQLite) so they survive closing the browser.
// There is no login: a random id kept in this browser says which chats are yours.
// If the server can't be reached, the app keeps working from sessionStorage.

const fallbackClientId = crypto.randomUUID();
let serverSaveTimer = null;

function getClientId() {
  try {
    let id = localStorage.getItem("clientId");
    if (!id) {
      id = crypto.randomUUID();
      localStorage.setItem("clientId", id);
    }
    return id;
  } catch (error) {
    return fallbackClientId;
  }
}

function scheduleServerSave() {
  window.clearTimeout(serverSaveTimer);
  serverSaveTimer = window.setTimeout(saveToServer, 700);
}

async function saveToServer() {
  if (!selectedDocument || !history.length) return;
  try {
    await fetch(`/api/chats/${encodeURIComponent(chatId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        client_id: getClientId(),
        document: selectedDocument,
        messages: history.map(({ role, content, mode, meta }) => ({ role, content, mode, meta })),
      }),
    });
    chatCache.latest[selectedDocument] = { id: chatId, document: selectedDocument, messages: history.slice() };
    writeChatCache();
    refreshRecentChats();
  } catch (error) {
    // Offline or the server is restarting: the browser copy still holds the chat.
  }
}

function showChat(chat) {
  chatId = chat.id;
  history = chat.messages;
  chatsByDocument[selectedDocument] = { chatId, history };
  persistChats();
  messagesElement.replaceChildren();
  renderHistory();
  renderRecentChats();
}

// The saved chats are fetched once, when the page opens, and kept for as long as the
// tab is open (sessionStorage). Opening a report then shows its chat without waiting
// for the server; the list is refreshed from the server in the background.
function readChatCache() {
  try {
    return JSON.parse(sessionStorage.getItem("chatCache") || "null") || { chats: [], latest: {} };
  } catch (error) {
    return { chats: [], latest: {} };
  }
}

let chatCache = readChatCache();

function writeChatCache() {
  try {
    sessionStorage.setItem("chatCache", JSON.stringify(chatCache));
  } catch (error) {
    // Storage full or blocked: the cache just isn't kept.
  }
}

async function prefetchChats() {
  try {
    const response = await fetch(`/api/chat-bootstrap?client_id=${getClientId()}`);
    if (!response.ok) return;
    chatCache = await response.json();
    writeChatCache();
    if (selectedDocument) {
      renderRecentChats();
      if (!history.length && !busy) restoreFromServer(selectedDocument);
    }
  } catch (error) {
    // Offline: whatever is already cached keeps working.
  }
}

// A fresh browser (or a closed one) has no local chat: bring back the latest saved one.
async function restoreFromServer(filename) {
  renderRecentChats();
  refreshRecentChats();
  if (history.length) return;
  const cached = chatCache.latest[filename];
  if (cached) {
    if (selectedDocument === filename && !history.length && !busy) showChat(cached);
    return;
  }
  try {
    const listed = await fetch(`/api/chats?client_id=${getClientId()}&document=${encodeURIComponent(filename)}`);
    if (!listed.ok) return;
    const { chats } = await listed.json();
    if (!chats.length) return;
    const response = await fetch(`/api/chats/${chats[0].id}?client_id=${getClientId()}`);
    if (!response.ok) return;
    const chat = await response.json();
    // The user may have started typing while this loaded.
    if (selectedDocument !== filename || history.length || busy) return;
    showChat(chat);
  } catch (error) {
    // Nothing saved, or no connection: start fresh as before.
  }
}

async function openSavedChat(id) {
  if (busy || id === chatId) return;
  try {
    const response = await fetch(`/api/chats/${id}?client_id=${getClientId()}`);
    if (!response.ok) throw new Error("not found");
    showChat(await response.json());
  } catch (error) {
    refreshRecentChats();
  }
}

async function deleteSavedChat(id) {
  if (busy) return;
  try {
    await fetch(`/api/chats/${id}?client_id=${getClientId()}`, { method: "DELETE" });
  } catch (error) {
    return;
  }
  chatCache.chats = chatCache.chats.filter((chat) => chat.id !== id);
  Object.keys(chatCache.latest).forEach((name) => {
    if (chatCache.latest[name].id === id) delete chatCache.latest[name];
  });
  writeChatCache();
  if (id === chatId) newChat();
  renderRecentChats();
}

// Draws the sidebar list from the cache (instant, no network).
function renderRecentChats() {
  const section = document.querySelector("#recent-chats-section");
  const list = document.querySelector("#recent-chats");
  if (!section || !list || !selectedDocument) return;
  const chats = chatCache.chats.filter((chat) => chat.document === selectedDocument);
  section.hidden = chats.length === 0;
  list.replaceChildren(...chats.slice(0, 8).map((chat) => {
    const row = document.createElement("div");
    row.className = `recent-chat${chat.id === chatId ? " active" : ""}`;
    const open = document.createElement("button");
    open.type = "button";
    open.className = "recent-chat-open";
    open.textContent = chat.title;
    open.title = chat.title;
    open.addEventListener("click", () => openSavedChat(chat.id));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "recent-chat-delete";
    remove.setAttribute("aria-label", "Delete this chat");
    remove.textContent = "\u00d7";
    remove.addEventListener("click", () => deleteSavedChat(chat.id));
    row.append(open, remove);
    return row;
  }));
}

// Refreshes this report's part of the cache from the server, then redraws.
async function refreshRecentChats() {
  if (!selectedDocument) return;
  const filename = selectedDocument;
  try {
    const response = await fetch(`/api/chats?client_id=${getClientId()}&document=${encodeURIComponent(filename)}`);
    if (!response.ok) return;
    const { chats } = await response.json();
    chatCache.chats = chatCache.chats.filter((chat) => chat.document !== filename).concat(chats);
    writeChatCache();
    if (filename === selectedDocument) renderRecentChats();
  } catch (error) {
    // The list is a convenience; ignore failures.
  }
}

// Opening a chat tells the server to send one tiny request to Gemini, so an overloaded
// model is noticed before the first question. No chat text or report data is sent.
function warmModel() {
  fetch("/api/warm", { method: "POST" }).catch(() => {});
}

prefetchChats();
updateSendButton();
setSearchMode(searchMode);
loadModelName();

// Resume the chat the user was already in (consistent with chatId/history
// already persisting across reloads); otherwise land on the files view, as
// required - no chat is shown until a report is explicitly selected.
if (selectedDocument) {
  chatDocNameText.textContent = selectedDocument;
  promptInput.placeholder = "Ask about this report…";
  chatDocNameText.closest(".chat-doc-pill").title = selectedDocument;
  loadChatFor(selectedDocument);
  renderHistory();
  restoreFromServer(selectedDocument);
  warmModel();
  showView("chat");
  loadStarterQuestions(selectedDocument);
} else {
  showView("files");
  setFilesTab(filesTab);
}
document.querySelectorAll(".view-toggle [data-tab]").forEach((button) => {
  button.addEventListener("click", () => {
    if (button.dataset.tab === "drilling") openDrillingChat();
    else setFilesTab(button.dataset.tab);
  });
});

// Drilling engineer mode: a chat with no report. Calculations use only the numbers typed in the question.
const DRILLING_SOURCE = "Drilling engineer";
function openDrillingChat() {
  selectedDocument = DRILLING_SOURCE;
  sessionStorage.setItem("selectedDocument", DRILLING_SOURCE);
  chatDocNameText.textContent = "Drilling engineer mode (no report)";
  chatDocNameText.closest(".chat-doc-pill").title = "Calculators only; no report is used";
  loadChatFor(DRILLING_SOURCE);
  messagesElement.replaceChildren();
  renderHistory();
  restoreFromServer(DRILLING_SOURCE);
  showReferencesPlaceholder("Calculators show their formula, inputs and working in the answer.");
  const welcomeCopy = document.querySelector("#welcome-copy");
  if (welcomeCopy) welcomeCopy.textContent = "Pick an equation or type the values. Every answer shows the formula, inputs and working.";
  promptInput.placeholder = "Type values for an equation";
  showView("chat");
  updateSendButton();
  promptInput.focus();
  const container = document.querySelector("#suggestions");
  container.replaceChildren();
  // The suggestions are the equations set up in Settings (built-in and admin-added), each with an example.
  fetch("/api/equations").then((r) => (r.ok ? r.json() : { equations: [] })).then(({ equations }) => {
    if (selectedDocument !== DRILLING_SOURCE) return;
    equations.forEach((eq) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "suggestion";
      button.innerHTML = `<span class="suggestion-icon" aria-hidden="true">${SUGGESTION_ICON}</span><span class="suggestion-text"></span><span class="suggestion-arrow" aria-hidden="true">${SUGGESTION_ARROW}</span>`;
      button.querySelector(".suggestion-text").textContent = eq.example;
      button.title = `${eq.name}: ${eq.formula}`;
      button.addEventListener("click", () => sendMessage(eq.example));
      container.append(button);
    });
  }).catch(() => {});
}

// --- Connected tools panel ---------------------------------------------------
// Shows each MCP server the app uses and the tools it offers. Checking only lists
// tools (the server is started, asked, and closed); nothing is sent to Slack/GitHub.

const toolsModal = document.querySelector("#tools-modal");
const toolsList = document.querySelector("#tools-list");
const toolCards = new Map();
const toolResults = new Map();

function makeEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

async function setServiceSwitch(service, on, toggle) {
  toggle.disabled = true;
  try {
    const response = await fetch(`/api/integrations/${encodeURIComponent(service.id)}/switch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ on }),
    });
    if (!response.ok) throw new Error("Could not change the setting.");
    Object.assign(service, await response.json());
  } catch (error) {
    service.switchError = error.message || "Could not change the setting.";
  }
  renderToolCard(service, toolResults.get(service.id) || null, false);
}

function renderToolCard(service, result, checking) {
  const card = toolCards.get(service.id) || makeEl("div", "tool-card");
  toolCards.set(service.id, card);
  toolResults.set(service.id, result);
  card.replaceChildren();
  const head = makeEl("div", "tool-card-head");
  head.append(makeEl("h3", "", service.name));
  let state;
  if (checking) state = makeEl("span", "tool-state busy", "Connecting to the MCP server...");
  else if (result && result.connected) state = makeEl("span", "tool-state ok", `Connected (${result.seconds}s)`);
  else if (result) state = makeEl("span", "tool-state bad", "Not connected");
  else state = makeEl("span", "tool-state", "Not checked");
  head.append(state);
  const toggle = makeEl("button", "tool-switch");
  toggle.type = "button";
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-checked", String(Boolean(service.switch_on)));
  toggle.setAttribute("aria-label", `${service.name} alerts`);
  toggle.title = service.switch_on ? "Alerts on - click to turn off" : "Alerts off - click to turn on";
  toggle.addEventListener("click", () => setServiceSwitch(service, !service.switch_on, toggle));
  head.append(toggle);
  card.append(head, makeEl("p", "tool-package", service.package), makeEl("p", "tool-purpose", service.purpose));
  card.append(makeEl("p", "tool-note", service.active ? "Alerts to this service are on." : service.status));
  if (service.switchError) card.append(makeEl("p", "tool-error", service.switchError));
  if (result && !result.connected) card.append(makeEl("p", "tool-error", result.error));
  if (result && result.connected) {
    const used = new Set(result.uses.map((item) => item.tool).filter(Boolean));
    const uses = makeEl("div", "tool-uses");
    result.uses.forEach((item) => {
      const chip = makeEl("span", "", `${item.action}: `);
      chip.append(makeEl("b", "", item.tool || "no matching tool"));
      uses.append(chip);
    });
    card.append(uses);
    const names = makeEl("ul", "tool-names");
    result.tools.forEach((tool) => {
      const row = makeEl("li", used.has(tool.name) ? "used" : "");
      row.append(makeEl("code", "", tool.name), makeEl("span", "", tool.description));
      names.append(row);
    });
    card.append(makeEl("p", "tool-note", `${result.tools.length} tools offered by this server. The ones this app uses are in green.`), names);
  }
  return card;
}

async function checkService(service) {
  renderToolCard(service, null, true);
  try {
    const response = await fetch(`/api/integrations/${encodeURIComponent(service.id)}/check`, { method: "POST" });
    if (!response.ok) throw new Error("The check failed.");
    renderToolCard(service, await response.json(), false);
  } catch (error) {
    renderToolCard(service, { connected: false, error: error.message || "The check failed." }, false);
  }
}

// --- Ask before sending ------------------------------------------------------
// With "Ask before sending" on, anomaly alerts wait here until a person sends or dismisses them.

const approvalBox = document.querySelector("#approval-box");

function describeAlert(alert) {
  const service = alert.service === "github" ? "GitHub issue" : "Slack message";
  const count = alert.findings.length;
  return `${service} about ${alert.report} - ${count} ${count === 1 ? "issue" : "issues"}`;
}

function renderApproval(state) {
  document.querySelectorAll("[data-open-tools]").forEach((button) => {
    let badge = button.querySelector(".tools-badge");
    if (!state.pending.length) { badge?.remove(); return; }
    if (!badge) { badge = makeEl("span", "tools-badge"); button.append(badge); }
    badge.textContent = String(state.pending.length);
  });
  approvalBox.replaceChildren();
  const head = makeEl("div", "approval-head");
  const label = makeEl("div", "approval-label");
  label.append(makeEl("b", "", "Ask before sending"),
    makeEl("span", "", "Hold Slack and GitHub alerts until you approve each one."));
  const toggle = makeEl("button", "tool-switch");
  toggle.type = "button";
  toggle.setAttribute("role", "switch");
  toggle.setAttribute("aria-checked", String(Boolean(state.ask)));
  toggle.setAttribute("aria-label", "Ask before sending alerts");
  toggle.addEventListener("click", () => postApproval("/api/alerts/approval", { on: !state.ask }));
  head.append(label, toggle);
  approvalBox.append(head);
  state.pending.forEach((alert) => approvalBox.append(buildAlertRow(alert)));
  // Redraw the Notifications tab only when something changed, so the 15-second check does not make it blink.
  const signature = JSON.stringify(state);
  if (settingsNotificationsOpen() && signature !== lastApprovalSignature) renderNotifications();
  lastApprovalSignature = signature;
}
let lastApprovalSignature = "";

// One held alert with Send / Dismiss. Used in Connected tools and in Settings > Notifications.
function buildAlertRow(alert) {
  const row = makeEl("div", "approval-row");
  const text = makeEl("div", "approval-text");
  text.append(makeEl("b", "", describeAlert(alert)));
  alert.findings.slice(0, 3).forEach((finding) => {
    const where = [finding.section, finding.page_number ? `p. ${finding.page_number}` : ""].filter(Boolean).join(", ");
    text.append(makeEl("span", "", `${where ? where + ": " : ""}${finding.message}`));
  });
  if (alert.findings.length > 3) text.append(makeEl("span", "", `...and ${alert.findings.length - 3} more`));
  const send = makeEl("button", "primary-button", "Send");
  send.type = "button";
  send.addEventListener("click", () => { send.disabled = true; postApproval(`/api/alerts/pending/${alert.id}/send`); });
  const dismiss = makeEl("button", "secondary-button", "Dismiss");
  dismiss.type = "button";
  dismiss.addEventListener("click", () => { dismiss.disabled = true; postApproval(`/api/alerts/pending/${alert.id}/dismiss`); });
  row.append(text, send, dismiss);
  return row;
}

function settingsNotificationsOpen() {
  const overlay = document.querySelector("#settings-overlay");
  const pane = document.querySelector('[data-settings-pane="notifications"]');
  return Boolean(overlay && !overlay.hidden && pane && !pane.hidden);
}

async function postApproval(url, body) {
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (response.ok) renderApproval(await response.json());
    else loadApproval();
  } catch (error) {
    loadApproval();
  }
}

async function loadApproval() {
  if (document.body.classList.contains("role-user")) return; // only admins handle alerts
  try {
    const response = await fetch("/api/alerts/pending");
    if (response.ok) renderApproval(await response.json());
  } catch (error) { /* offline: keep what is shown */ }
}

loadApproval();
setInterval(loadApproval, 15000);

async function openToolsPanel() {
  toolsModal.hidden = false;
  loadApproval();
  toolsList.replaceChildren(makeEl("p", "tools-intro", "Loading..."));
  try {
    const response = await fetch("/api/integrations");
    if (!response.ok) {
      throw new Error(response.status === 404
        ? "The server is running an older version of the app. Restart the server and try again."
        : "Could not load the services.");
    }
    const { services } = await response.json();
    toolsList.replaceChildren();
    toolCards.clear();
    services.forEach((service) => {
      toolsList.append(renderToolCard(service, null, false));
      if (service.can_check) checkService(service);
      else renderToolCard(service, { connected: false, error: service.status }, false);
    });
    toolsModal.services = services;
  } catch (error) {
    toolsList.replaceChildren(makeEl("p", "tool-error", error.message));
  }
}

function closeToolsPanel() {
  toolsModal.hidden = true;
}

document.querySelectorAll("[data-open-tools]").forEach((button) => button.addEventListener("click", openToolsPanel));
document.querySelector("#close-tools").addEventListener("click", closeToolsPanel);
document.querySelector("#tools-refresh").addEventListener("click", () => {
  (toolsModal.services || []).filter((service) => service.can_check).forEach(checkService);
});
toolsModal.addEventListener("click", (event) => {
  if (event.target === toolsModal) closeToolsPanel();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !toolsModal.hidden) closeToolsPanel();
});


// --- Settings sidebar (gear on the files page) ---------------------------------
// Account, Notifications (which services get anomaly alerts) and Appearance.

const settingsOverlay = document.querySelector("#settings-overlay");

function makeSwitch(label, on, onClick) {
  const button = makeEl("button", "tool-switch");
  button.type = "button";
  button.setAttribute("role", "switch");
  button.setAttribute("aria-checked", String(Boolean(on)));
  button.setAttribute("aria-label", label);
  button.addEventListener("click", () => { button.disabled = true; onClick(); });
  return button;
}

function settingsRow(title, note, control) {
  const row = makeEl("div", "settings-row");
  const text = makeEl("div", "settings-row-text");
  text.append(makeEl("b", "", title), makeEl("span", "", note));
  row.append(text, control);
  return row;
}

async function renderNotifications() {
  const pane = document.querySelector('[data-settings-pane="notifications"]');
  if (!pane.children.length) pane.replaceChildren(makeEl("p", "tools-intro", "Loading..."));
  try {
    const [servicesResponse, approvalResponse] = await Promise.all([fetch("/api/integrations"), fetch("/api/alerts/pending")]);
    if (!servicesResponse.ok) throw new Error("Could not load the notification settings. Restart the server and try again.");
    const { services } = await servicesResponse.json();
    const approval = approvalResponse.ok ? await approvalResponse.json() : { ask: false };
    pane.replaceChildren(makeEl("p", "tools-intro",
      "When a report has values that cannot be right, an alert goes only to the services switched on here."));
    services.forEach((service) => {
      const control = makeSwitch(`${service.name} alerts`, service.switch_on, async () => {
        const reply = await fetch(`/api/integrations/${encodeURIComponent(service.id)}/switch`, {
          method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ on: !service.switch_on }),
        });
        renderNotifications();
        if (reply.ok) loadApproval();
      });
      const note = service.switch_on && !service.active ? service.status : service.purpose;
      pane.append(settingsRow(service.name, note, control));
    });
    pane.append(settingsRow("Ask before sending", "Hold each alert until you approve it below. A service switched off skips its alerts instead of holding them.",
      makeSwitch("Ask before sending alerts", approval.ask, async () => {
        await postApproval("/api/alerts/approval", { on: !approval.ask });
      })));
    const waiting = approval.pending || [];
    const box = makeEl("div", "approval-box");
    box.append(makeEl("b", "", waiting.length ? `Waiting for your approval (${waiting.length})` : "Waiting for your approval"));
    if (!waiting.length) {
      box.append(makeEl("p", "tool-note", approval.ask
        ? "Nothing is waiting. Held alerts will appear here."
        : "Ask before sending is off, so alerts are sent straight away."));
    }
    waiting.forEach((alert) => box.append(buildAlertRow(alert)));
    pane.append(box);
  } catch (error) {
    pane.replaceChildren(makeEl("p", "tool-error", error.message));
  }
}

async function renderAccount() {
  const pane = document.querySelector('[data-settings-pane="account"]');
  pane.replaceChildren();
  let info = null;
  try { info = await (await fetch("/health")).json(); } catch (error) { /* shown as unknown */ }
  const rows = [
    ["Workspace", "LMKR Well Assistant (this computer)"],
    ["Answers come from", info ? `${info.provider} - ${info.model}` : "unknown"],
    ["Where your reports live", info && info.local ? "On this computer" : "Indexed on this computer; questions are sent to the model provider"],
  ];
  rows.forEach(([title, value]) => pane.append(settingsRow(title, value, makeEl("span"))));
}

function renderAppearance() {
  const pane = document.querySelector('[data-settings-pane="appearance"]');
  const light = document.documentElement.getAttribute("data-theme") === "light";
  pane.replaceChildren(settingsRow("Light theme", "Switch between the dark and light look.", makeSwitch("Light theme", light, () => {
    document.querySelector(".theme-toggle").click();
    renderAppearance();
  })));
}

const settingsRenderers = { account: renderAccount, notifications: renderNotifications, appearance: renderAppearance };

function showSettingsTab(name) {
  document.querySelectorAll("[data-settings-tab]").forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.settingsTab === name)));
  document.querySelectorAll("[data-settings-pane]").forEach((pane) => { pane.hidden = pane.dataset.settingsPane !== name; });
  settingsRenderers[name]();
}

document.querySelector("#open-settings").addEventListener("click", () => { settingsOverlay.hidden = false; showSettingsTab("account"); });
document.querySelectorAll("[data-settings-tab]").forEach((tab) => tab.addEventListener("click", () => showSettingsTab(tab.dataset.settingsTab)));
document.querySelector("#close-settings").addEventListener("click", () => { settingsOverlay.hidden = true; });
settingsOverlay.addEventListener("click", (event) => { if (event.target === settingsOverlay) settingsOverlay.hidden = true; });
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !settingsOverlay.hidden) settingsOverlay.hidden = true; });
