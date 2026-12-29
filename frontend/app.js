import { escapeHtml, renderMarkdown } from "./markdown.js";

const SESSION_KEY_STORAGE = "gemini_chatbot_session_api_key";
const THEME_STORAGE = "gemini_chatbot_theme";

const SYSTEM_PRESETS = {
  default: "You are a helpful, clear, and concise AI assistant.",
  coder:
    "You are an expert software engineer and coding tutor. Provide clean, well-structured code examples, explain key trade-offs clearly, and highlight potential edge cases.",
  writer:
    "You are a thoughtful writing editor. Improve clarity, tone, and structure while preserving the author's voice, and explain major revisions briefly.",
  concise:
    "Answer directly and concisely using bullet points when helpful. Skip unnecessary filler.",
};

const STARTER_PROMPTS = [
  {
    title: "Explain a concept",
    subtitle: "Break down RAG vs fine-tuning clearly",
    prompt: "Explain the difference between RAG (Retrieval-Augmented Generation) and fine-tuning in plain language, with a quick comparison table.",
  },
  {
    title: "Write clean code",
    subtitle: "FastAPI + SQLite starter snippet",
    prompt: "Write a clean Python helper using sqlite3 with WAL mode, foreign keys, and parameterized queries, plus brief usage notes.",
  },
  {
    title: "Brainstorm ideas",
    subtitle: "Weekend full-stack AI app concepts",
    prompt: "Give me 5 practical weekend project ideas that combine a conversational chatbot with useful everyday workflows.",
  },
  {
    title: "Summarize & plan",
    subtitle: "Turn a messy goal into milestones",
    prompt: "Help me build a 7-day learning plan to go from zero to deploying my first full-stack Gemini API application.",
  },
];

const state = {
  config: {
    has_server_key: false,
    default_model: "gemini-helium",
    default_system_instruction: SYSTEM_PRESETS.default,
    max_upload_mb: 10,
    max_attachments: 5,
    curated_models: [],
  },
  models: [],
  modelsLive: false,
  conversations: [],
  activeConversation: null,
  messages: [],
  pendingAttachments: [],
  editingMessageId: null,
  draftSettings: {
    model: "gemini-helium",
    system_instruction: SYSTEM_PRESETS.default,
    temperature: 0.7,
    max_output_tokens: null,
  },
  isStreaming: false,
  abortController: null,
  searchTimer: null,
  confirmResolver: null,
};

const el = {};

function cacheElements() {
  const ids = [
    "appShell",
    "sidebarBackdrop",
    "sidebar",
    "brandBtn",
    "collapseSidebarBtn",
    "openSidebarBtn",
    "newChatBtn",
    "searchInput",
    "conversationList",
    "openSettingsFromSidebar",
    "apiStatusDot",
    "apiStatusText",
    "chatTitle",
    "headerModelSelect",
    "exportMenuWrap",
    "exportMenuBtn",
    "exportDropdown",
    "themeToggleBtn",
    "themeIconSun",
    "themeIconMoon",
    "openSettingsBtn",
    "messagesViewport",
    "messagesContainer",
    "composerRegion",
    "dropOverlay",
    "editBanner",
    "cancelEditBtn",
    "attachmentStrip",
    "fileInput",
    "attachBtn",
    "messageInput",
    "sendBtn",
    "sendIcon",
    "stopIcon",
    "keyInlineNotice",
    "inlineKeyBtn",
    "settingsModal",
    "closeSettingsBtn",
    "apiKeyInput",
    "serverKeyBadge",
    "toggleKeyVisBtn",
    "testKeyBtn",
    "clearSessionKeyBtn",
    "keyFeedback",
    "settingsModelSelect",
    "customModelInput",
    "presetChips",
    "systemInstructionInput",
    "temperatureInput",
    "temperatureValue",
    "maxTokensInput",
    "clearAllChatsBtn",
    "cancelSettingsBtn",
    "saveSettingsBtn",
    "confirmModal",
    "confirmTitle",
    "confirmMessage",
    "confirmCancelBtn",
    "confirmOkBtn",
    "imageModal",
    "closeImageModalBtn",
    "lightboxImg",
    "toastContainer",
  ];
  for (const id of ids) {
    el[id] = document.getElementById(id);
  }
}

/* Utilities */
function getSessionApiKey() {
  try {
    return (sessionStorage.getItem(SESSION_KEY_STORAGE) || "").trim();
  } catch {
    return "";
  }
}

function setSessionApiKey(key) {
  try {
    const cleaned = String(key || "").trim();
    if (cleaned) sessionStorage.setItem(SESSION_KEY_STORAGE, cleaned);
    else sessionStorage.removeItem(SESSION_KEY_STORAGE);
  } catch {
    // Ignore storage quota / privacy mode issues
  }
}

function hasAnyApiKey() {
  return Boolean(state.config.has_server_key || getSessionApiKey());
}

function buildHeaders(extra = {}) {
  const headers = { ...extra };
  const sessionKey = getSessionApiKey();
  if (sessionKey) headers["X-Gemini-Api-Key"] = sessionKey;
  return headers;
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: buildHeaders(options.headers || {}),
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) detail = data.detail;
    } catch {
      // Fallback to status message
    }
    throw new Error(detail);
  }
  return res;
}

function showToast(message, type = "info") {
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = message;
  el.toastContainer.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transition = "opacity 0.2s ease";
    setTimeout(() => toast.remove(), 220);
  }, 3400);
}

function openConfirm({ title, message, confirmLabel = "Delete" }) {
  el.confirmTitle.textContent = title;
  el.confirmMessage.textContent = message;
  el.confirmOkBtn.textContent = confirmLabel;
  el.confirmModal.classList.remove("hidden");
  return new Promise((resolve) => {
    state.confirmResolver = resolve;
  });
}

function closeConfirm(result) {
  el.confirmModal.classList.add("hidden");
  const resolver = state.confirmResolver;
  state.confirmResolver = null;
  if (resolver) resolver(result);
}

function formatBytes(bytes) {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function autoResizeTextarea() {
  el.messageInput.style.height = "auto";
  const next = Math.min(el.messageInput.scrollHeight, 200);
  el.messageInput.style.height = `${next}px`;
}

function scrollToBottom(force = false) {
  const vp = el.messagesViewport;
  const nearBottom = vp.scrollHeight - vp.scrollTop - vp.clientHeight < 140;
  if (force || nearBottom) {
    vp.scrollTop = vp.scrollHeight;
  }
}

function getActiveSettings() {
  if (state.activeConversation) {
    return {
      model: state.activeConversation.model,
      system_instruction: state.activeConversation.system_instruction,
      temperature: state.activeConversation.temperature,
      max_output_tokens: state.activeConversation.max_output_tokens,
    };
  }
  return { ...state.draftSettings };
}

/* Theme */
function applyTheme(theme) {
  const resolved = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", resolved);
  el.themeIconSun.classList.toggle("hidden", resolved !== "dark");
  el.themeIconMoon.classList.toggle("hidden", resolved !== "light");
  try {
    localStorage.setItem(THEME_STORAGE, resolved);
  } catch {
    // ignore
  }
}

function initTheme() {
  let saved = "dark";
  try {
    saved = localStorage.getItem(THEME_STORAGE) || "dark";
  } catch {
    saved = "dark";
  }
  applyTheme(saved);
}

/* API Key Status & Models */
function updateApiKeyUI() {
  const sessionKey = getSessionApiKey();
  const hasServer = state.config.has_server_key;
  const ready = hasServer || Boolean(sessionKey);

  el.apiStatusDot.classList.toggle("ready", ready);
  el.apiStatusDot.classList.toggle("missing", !ready);

  if (sessionKey) {
    el.apiStatusText.textContent = "Using tab API key";
  } else if (hasServer) {
    el.apiStatusText.textContent = "Gemini API connected (.env)";
  } else {
    el.apiStatusText.textContent = "Add Gemini API key";
  }

  el.keyInlineNotice.classList.toggle("hidden", ready);

  if (sessionKey) {
    el.serverKeyBadge.textContent = "Tab key active";
    el.serverKeyBadge.className = "badge ok";
  } else if (hasServer) {
    el.serverKeyBadge.textContent = "Configured in .env";
    el.serverKeyBadge.className = "badge ok";
  } else {
    el.serverKeyBadge.textContent = "Not configured";
    el.serverKeyBadge.className = "badge warn";
  }
}

function populateModelSelects(selectedModel) {
  const list = state.models.length ? state.models : state.config.curated_models;
  const current = selectedModel || state.config.default_model;

  const options = list.map((m) => ({
    id: m.id,
    label: m.display_name && m.display_name !== m.id ? `${m.display_name} (${m.id})` : m.id,
  }));

  if (current && !options.some((o) => o.id === current)) {
    options.unshift({ id: current, label: `${current} (custom)` });
  }

  for (const select of [el.headerModelSelect, el.settingsModelSelect]) {
    select.innerHTML = "";
    for (const opt of options) {
      const optionEl = document.createElement("option");
      optionEl.value = opt.id;
      optionEl.textContent = select === el.headerModelSelect
        ? (list.find((m) => m.id === opt.id)?.display_name || opt.id)
        : opt.label;
      if (opt.id === current) optionEl.selected = true;
      select.appendChild(optionEl);
    }
  }
}

async function refreshModels({ strict = false } = {}) {
  const url = strict ? "/api/models?strict=1" : "/api/models";
  const res = await apiFetch(url);
  const data = await res.json();
  state.models = Array.isArray(data.models) ? data.models : [];
  state.modelsLive = Boolean(data.live);

  const settings = getActiveSettings();
  let nextModel = settings.model;
  if (state.modelsLive && state.models.length && !state.models.some((m) => m.id === nextModel)) {
    // Keep custom selections only if user already picked one in an active chat
    if (!state.activeConversation) {
      nextModel = state.models[0].id;
      state.draftSettings.model = nextModel;
    }
  }
  populateModelSelects(nextModel);
  return data;
}

/* Conversations Sidebar */
function groupLabelForDate(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "Conversations";
  const now = new Date();
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const dayMs = 86_400_000;
  const ts = date.getTime();
  if (ts >= startToday) return "Today";
  if (ts >= startToday - dayMs) return "Yesterday";
  if (ts >= startToday - 7 * dayMs) return "Previous 7 Days";
  return "Older";
}

function renderConversationList() {
  const container = el.conversationList;
  container.innerHTML = "";

  if (!state.conversations.length) {
    const empty = document.createElement("div");
    empty.className = "conv-empty";
    empty.textContent = el.searchInput.value.trim()
      ? "No matching chats found."
      : "No saved chats yet. Start a conversation!";
    container.appendChild(empty);
    return;
  }

  let currentGroup = "";
  for (const conv of state.conversations) {
    const group = groupLabelForDate(conv.updated_at);
    if (group !== currentGroup) {
      currentGroup = group;
      const label = document.createElement("div");
      label.className = "conv-group-label";
      label.textContent = group;
      container.appendChild(label);
    }

    const row = document.createElement("div");
    row.className = "conv-item" + (state.activeConversation?.id === conv.id ? " active" : "");
    row.dataset.id = conv.id;
    row.tabIndex = 0;

    const titleSpan = document.createElement("span");
    titleSpan.className = "conv-title-text";
    titleSpan.textContent = conv.title || "New chat";
    titleSpan.title = conv.title || "New chat";
    row.appendChild(titleSpan);

    const actions = document.createElement("div");
    actions.className = "conv-actions";

    const renameBtn = document.createElement("button");
    renameBtn.type = "button";
    renameBtn.className = "conv-action-btn";
    renameBtn.title = "Rename chat";
    renameBtn.setAttribute("aria-label", "Rename chat");
    renameBtn.innerHTML =
      `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">` +
      `<path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 1 1 3 3L7 19l-4 1 1-4 12.5-12.5z"/></svg>`;
    renameBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      startInlineRename(row, conv);
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "conv-action-btn delete";
    delBtn.title = "Delete chat";
    delBtn.setAttribute("aria-label", "Delete chat");
    delBtn.innerHTML =
      `<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">` +
      `<polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>` +
      `<path d="M10 11v6"/><path d="M14 11v6"/></svg>`;
    delBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      handleDeleteConversation(conv);
    });

    actions.append(renameBtn, delBtn);
    row.appendChild(actions);

    row.addEventListener("click", () => {
      if (state.isStreaming) return;
      loadConversation(conv.id);
      closeMobileSidebar();
    });
    row.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target === row && !state.isStreaming) {
        loadConversation(conv.id);
        closeMobileSidebar();
      }
    });

    container.appendChild(row);
  }
}

function startInlineRename(row, conv) {
  const titleSpan = row.querySelector(".conv-title-text");
  if (!titleSpan) return;
  const input = document.createElement("input");
  input.type = "text";
  input.className = "conv-rename-input";
  input.value = conv.title || "New chat";
  titleSpan.replaceWith(input);
  input.focus();
  input.select();

  let committed = false;
  const commit = async () => {
    if (committed) return;
    committed = true;
    const nextTitle = input.value.trim() || "New chat";
    if (nextTitle === conv.title) {
      renderConversationList();
      return;
    }
    try {
      const res = await apiFetch(`/api/conversations/${conv.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: nextTitle }),
      });
      const data = await res.json();
      if (state.activeConversation?.id === conv.id) {
        state.activeConversation = data.conversation;
        el.chatTitle.textContent = data.conversation.title;
      }
      await loadConversations(el.searchInput.value);
    } catch (err) {
      showToast(err.message, "error");
      renderConversationList();
    }
  };

  input.addEventListener("click", (e) => e.stopPropagation());
  input.addEventListener("blur", commit);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      commit();
    } else if (e.key === "Escape") {
      committed = true;
      renderConversationList();
    }
  });
}

async function loadConversations(query = "") {
  const qs = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
  const res = await apiFetch(`/api/conversations${qs}`);
  const data = await res.json();
  state.conversations = Array.isArray(data.conversations) ? data.conversations : [];
  renderConversationList();
}

async function loadConversation(id) {
  try {
    const res = await apiFetch(`/api/conversations/${id}`);
    const data = await res.json();
    state.activeConversation = data.conversation;
    state.messages = Array.isArray(data.messages) ? data.messages : [];
    state.editingMessageId = null;
    updateEditBanner();
    el.chatTitle.textContent = state.activeConversation.title;
    el.exportMenuBtn.disabled = state.messages.length === 0;
    populateModelSelects(state.activeConversation.model);
    renderConversationList();
    renderMessages();
    scrollToBottom(true);
  } catch (err) {
    showToast(err.message, "error");
  }
}

function startNewChat() {
  if (state.isStreaming) {
    stopStreaming();
  }
  state.activeConversation = null;
  state.messages = [];
  state.pendingAttachments = [];
  state.editingMessageId = null;
  updateEditBanner();
  renderAttachmentStrip();
  el.chatTitle.textContent = "New chat";
  el.exportMenuBtn.disabled = true;
  populateModelSelects(state.draftSettings.model);
  renderConversationList();
  renderMessages();
  closeMobileSidebar();
  el.messageInput.focus();
}

async function handleDeleteConversation(conv) {
  const confirmed = await openConfirm({
    title: "Delete conversation?",
    message: `Delete "${conv.title}" and any uploaded files only used in it? This cannot be undone.`,
    confirmLabel: "Delete",
  });
  if (!confirmed) return;

  try {
    await apiFetch(`/api/conversations/${conv.id}`, { method: "DELETE" });
    if (state.activeConversation?.id === conv.id) {
      startNewChat();
    }
    await loadConversations(el.searchInput.value);
    showToast("Conversation deleted.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* Messages Rendering */
function createSparkAvatar() {
  const avatar = document.createElement("div");
  avatar.className = "avatar";
  avatar.setAttribute("aria-hidden", "true");
  avatar.innerHTML =
    `<svg viewBox="0 0 24 24" width="16" height="16" fill="none">` +
    `<path d="M12 2.5l2.2 6.8L21 11.5l-6.8 2.2L12 20.5l-2.2-6.8L3 11.5l6.8-2.2L12 2.5z" fill="#5b8cff"/></svg>`;
  return avatar;
}

function renderAttachmentItems(attachments) {
  if (!attachments || !attachments.length) return null;
  const wrap = document.createElement("div");
  wrap.className = "message-attachments";
  for (const att of attachments) {
    const url = `/api/uploads/${encodeURIComponent(att.stored_name)}`;
    if (att.kind === "image") {
      const img = document.createElement("img");
      img.className = "msg-img-thumb";
      img.src = url;
      img.alt = att.name || "Uploaded image";
      img.addEventListener("click", () => {
        el.lightboxImg.src = url;
        el.lightboxImg.alt = att.name || "Preview";
        el.imageModal.classList.remove("hidden");
      });
      wrap.appendChild(img);
    } else {
      const link = document.createElement("a");
      link.className = "msg-file-chip";
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.innerHTML =
        `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.8">` +
        `<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>` +
        `<polyline points="14 2 14 8 20 8"/></svg>`;
      const nameSpan = document.createElement("span");
      nameSpan.textContent = att.name || "file";
      nameSpan.title = `${att.name || "file"} (${formatBytes(att.size)})`;
      link.appendChild(nameSpan);
      wrap.appendChild(link);
    }
  }
  return wrap;
}

function createMessageElement(msg, index) {
  const row = document.createElement("article");
  row.className = `message-row ${msg.role}`;
  if (msg.isError) row.classList.add("error");
  if (index === state.messages.length - 1 && msg.role === "model" && !msg.isStreaming) {
    row.classList.add("always-show-actions");
  }
  if (msg.id) row.dataset.messageId = msg.id;

  if (msg.role === "model") {
    row.appendChild(createSparkAvatar());
  }

  const body = document.createElement("div");
  body.className = "message-body";

  const attNode = renderAttachmentItems(msg.attachments);
  if (attNode) body.appendChild(attNode);

  const bubble = document.createElement("div");
  bubble.className = "message-bubble";
  if (msg.role === "model") {
    bubble.classList.add("markdown-body");
    if (msg.isStreaming && !msg.content) {
      bubble.innerHTML = `<div class="thinking-dots" aria-label="Generating response"><span></span><span></span><span></span></div>`;
    } else if (msg.isError) {
      bubble.textContent = msg.content || "Something went wrong.";
    } else {
      bubble.innerHTML =
        renderMarkdown(msg.content) +
        (msg.isStreaming ? `<span class="stream-cursor" aria-hidden="true"></span>` : "");
    }
  } else {
    if (msg.content) bubble.textContent = msg.content;
    else bubble.classList.add("hidden");
  }
  body.appendChild(bubble);

  if (!msg.isStreaming) {
    const actions = document.createElement("div");
    actions.className = "message-actions";

    if (msg.content) {
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "msg-action-btn";
      copyBtn.textContent = "Copy";
      copyBtn.addEventListener("click", () => copyText(msg.content, copyBtn));
      actions.appendChild(copyBtn);
    }

    if (msg.role === "user" && msg.id && !state.isStreaming) {
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "msg-action-btn";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => beginEditMessage(msg));
      actions.appendChild(editBtn);
    }

    if (msg.role === "model" && !state.isStreaming) {
      const isLast = index === state.messages.length - 1;
      if (isLast && state.activeConversation) {
        const regenBtn = document.createElement("button");
        regenBtn.type = "button";
        regenBtn.className = "msg-action-btn";
        regenBtn.textContent = "Regenerate";
        regenBtn.addEventListener("click", () => handleRegenerate(msg.isError ? null : msg.id));
        actions.appendChild(regenBtn);
      }

      if (msg.prompt_tokens || msg.output_tokens) {
        const tok = document.createElement("span");
        tok.className = "token-badge";
        const parts = [];
        if (msg.prompt_tokens) parts.push(`${msg.prompt_tokens} in`);
        if (msg.output_tokens) parts.push(`${msg.output_tokens} out`);
        tok.textContent = `· ${parts.join(" / ")} tokens`;
        actions.appendChild(tok);
      }
    }

    body.appendChild(actions);
  }

  row.appendChild(body);
  return row;
}

function renderWelcome() {
  const wrap = document.createElement("div");
  wrap.className = "welcome-view";
  wrap.innerHTML =
    `<div class="welcome-emblem">` +
      `<svg viewBox="0 0 24 24" width="28" height="28" fill="none">` +
        `<path d="M12 2.5l2.2 6.8L21 11.5l-6.8 2.2L12 20.5l-2.2-6.8L3 11.5l6.8-2.2L12 2.5z" fill="#5b8cff"/>` +
      `</svg>` +
    `</div>` +
    `<h2>How can I help today?</h2>` +
    `<p class="welcome-subtitle">Multi-turn streaming chat powered by your Gemini API key, with local history, image/file attachments, and custom instructions.</p>`;

  const grid = document.createElement("div");
  grid.className = "starter-grid";
  for (const item of STARTER_PROMPTS) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "starter-card";
    card.innerHTML = `<strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.subtitle)}</span>`;
    card.addEventListener("click", () => {
      el.messageInput.value = item.prompt;
      autoResizeTextarea();
      el.messageInput.focus();
    });
    grid.appendChild(card);
  }
  wrap.appendChild(grid);
  return wrap;
}

function renderMessages() {
  const container = el.messagesContainer;
  container.innerHTML = "";
  if (!state.messages.length) {
    container.appendChild(renderWelcome());
    return;
  }
  state.messages.forEach((msg, idx) => {
    container.appendChild(createMessageElement(msg, idx));
  });
}

async function copyText(text, btn) {
  try {
    await navigator.clipboard.writeText(text);
    const original = btn.textContent;
    btn.textContent = "Copied";
    setTimeout(() => { btn.textContent = original; }, 1400);
  } catch {
    showToast("Could not copy to clipboard.", "error");
  }
}

/* Attachments */
function renderAttachmentStrip() {
  const strip = el.attachmentStrip;
  strip.innerHTML = "";
  if (!state.pendingAttachments.length) {
    strip.classList.add("hidden");
    return;
  }
  strip.classList.remove("hidden");

  for (const att of state.pendingAttachments) {
    const chip = document.createElement("div");
    chip.className = "pending-att";
    if (att.kind === "image") {
      const img = document.createElement("img");
      img.src = `/api/uploads/${encodeURIComponent(att.stored_name)}`;
      img.alt = att.name;
      chip.appendChild(img);
    }
    const name = document.createElement("span");
    name.className = "pending-att-name";
    name.textContent = att.name;
    name.title = `${att.name} (${formatBytes(att.size)})`;
    chip.appendChild(name);

    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "pending-att-remove";
    rm.setAttribute("aria-label", `Remove ${att.name}`);
    rm.innerHTML =
      `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">` +
      `<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`;
    rm.addEventListener("click", () => {
      state.pendingAttachments = state.pendingAttachments.filter((item) => item.id !== att.id);
      renderAttachmentStrip();
    });
    chip.appendChild(rm);
    strip.appendChild(chip);
  }
}

async function uploadFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;

  for (const file of files) {
    if (state.pendingAttachments.length >= state.config.max_attachments) {
      showToast(`Maximum ${state.config.max_attachments} attachments per message.`, "error");
      break;
    }
    if (file.size > state.config.max_upload_mb * 1024 * 1024) {
      showToast(`"${file.name}" exceeds the ${state.config.max_upload_mb} MB limit.`, "error");
      continue;
    }
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await apiFetch("/api/uploads", { method: "POST", body: form });
      const data = await res.json();
      state.pendingAttachments.push(data);
      renderAttachmentStrip();
    } catch (err) {
      showToast(err.message, "error");
    }
  }
  el.fileInput.value = "";
}

/* Edit & Resend */
function updateEditBanner() {
  el.editBanner.classList.toggle("hidden", !state.editingMessageId);
}

function beginEditMessage(msg) {
  state.editingMessageId = msg.id;
  state.pendingAttachments = Array.isArray(msg.attachments) ? [...msg.attachments] : [];
  el.messageInput.value = msg.content || "";
  autoResizeTextarea();
  updateEditBanner();
  renderAttachmentStrip();
  el.messageInput.focus();
}

function cancelEdit() {
  state.editingMessageId = null;
  state.pendingAttachments = [];
  el.messageInput.value = "";
  autoResizeTextarea();
  updateEditBanner();
  renderAttachmentStrip();
}

/* Streaming State */
function setStreamingUI(active) {
  state.isStreaming = active;
  el.sendBtn.classList.toggle("streaming", active);
  el.sendIcon.classList.toggle("hidden", active);
  el.stopIcon.classList.toggle("hidden", !active);
  el.sendBtn.title = active ? "Stop generating" : "Send message";
  el.sendBtn.setAttribute("aria-label", active ? "Stop generating" : "Send message");
  el.attachBtn.disabled = active;
  el.headerModelSelect.disabled = active;
}

function stopStreaming() {
  if (state.abortController) {
    state.abortController.abort();
    state.abortController = null;
  }
}

async function consumeSSEStream(response, placeholderMsg) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let gotDoneOrError = false;

  const updatePlaceholderDOM = () => {
    const lastRow = el.messagesContainer.lastElementChild;
    const bubble = lastRow?.querySelector(".message-bubble");
    if (!bubble) {
      renderMessages();
      scrollToBottom();
      return;
    }
    if (placeholderMsg.isError) {
      lastRow.classList.add("error");
      bubble.textContent = placeholderMsg.content;
    } else if (!placeholderMsg.content && placeholderMsg.isStreaming) {
      bubble.innerHTML = `<div class="thinking-dots" aria-label="Generating response"><span></span><span></span><span></span></div>`;
    } else {
      bubble.innerHTML =
        renderMarkdown(placeholderMsg.content) +
        (placeholderMsg.isStreaming ? `<span class="stream-cursor" aria-hidden="true"></span>` : "");
    }
    scrollToBottom();
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let sepIndex;
    while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
      const rawEvent = buffer.slice(0, sepIndex);
      buffer = buffer.slice(sepIndex + 2);
      if (!rawEvent.trim()) continue;

      let eventType = "message";
      const dataLines = [];
      for (const line of rawEvent.split("\n")) {
        if (line.startsWith("event:")) {
          eventType = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) continue;

      let payload;
      try {
        payload = JSON.parse(dataLines.join("\n"));
      } catch {
        continue;
      }

      if (eventType === "meta") {
        if (payload.conversation) {
          state.activeConversation = payload.conversation;
          el.chatTitle.textContent = payload.conversation.title;
        }
        if (payload.user_message) {
          const idx = state.messages.findIndex((m) => m.isTempUser);
          if (idx !== -1) state.messages[idx] = payload.user_message;
          renderMessages();
        }
        scrollToBottom(true);
      } else if (eventType === "token") {
        placeholderMsg.content += payload.text || "";
        updatePlaceholderDOM();
      } else if (eventType === "done") {
        gotDoneOrError = true;
        if (payload.message) {
          const idx = state.messages.indexOf(placeholderMsg);
          if (idx !== -1) state.messages[idx] = payload.message;
        }
      } else if (eventType === "error") {
        gotDoneOrError = true;
        placeholderMsg.isStreaming = false;
        placeholderMsg.isError = true;
        placeholderMsg.content = payload.message || "Gemini API error occurred.";
      }
    }
  }

  return gotDoneOrError;
}

async function handleSend() {
  if (state.isStreaming) {
    stopStreaming();
    return;
  }

  const text = el.messageInput.value.trim();
  const attachments = [...state.pendingAttachments];
  if (!text && !attachments.length) return;

  if (!hasAnyApiKey()) {
    openSettingsModal();
    showToast("Add your Gemini API key to start chatting.", "error");
    return;
  }

  const editId = state.editingMessageId;
  const settings = getActiveSettings();

  // Clear composer right away for responsive feel
  el.messageInput.value = "";
  autoResizeTextarea();
  state.pendingAttachments = [];
  state.editingMessageId = null;
  updateEditBanner();
  renderAttachmentStrip();

  setStreamingUI(true);
  const controller = new AbortController();
  state.abortController = controller;

  let conversationId = state.activeConversation?.id;
  if (!conversationId) {
    try {
      const res = await apiFetch("/api/conversations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: "New chat",
          model: settings.model,
          system_instruction: settings.system_instruction,
          temperature: settings.temperature,
          max_output_tokens: settings.max_output_tokens,
        }),
      });
      const data = await res.json();
      state.activeConversation = data.conversation;
      conversationId = data.conversation.id;
    } catch (err) {
      setStreamingUI(false);
      state.abortController = null;
      showToast(err.message, "error");
      return;
    }
  }

  if (editId) {
    const editIdx = state.messages.findIndex((m) => m.id === editId);
    if (editIdx !== -1) state.messages = state.messages.slice(0, editIdx);
  }

  const tempUserMsg = {
    role: "user",
    content: text,
    attachments,
    isTempUser: true,
  };
  const placeholderMsg = {
    role: "model",
    content: "",
    isStreaming: true,
    isError: false,
  };
  state.messages.push(tempUserMsg, placeholderMsg);
  renderMessages();
  scrollToBottom(true);

  try {
    const response = await apiFetch(`/api/conversations/${conversationId}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        attachments,
        model: settings.model,
        system_instruction: settings.system_instruction,
        temperature: settings.temperature,
        max_output_tokens: settings.max_output_tokens,
        edit_message_id: editId,
      }),
      signal: controller.signal,
    });
    await consumeSSEStream(response, placeholderMsg);
  } catch (err) {
    if (err.name === "AbortError") {
      placeholderMsg.isStreaming = false;
      if (!placeholderMsg.content) {
        state.messages = state.messages.filter((m) => m !== placeholderMsg);
      }
    } else {
      placeholderMsg.isStreaming = false;
      placeholderMsg.isError = true;
      placeholderMsg.content = err.message || "Failed to send message.";
    }
  } finally {
    placeholderMsg.isStreaming = false;
    state.abortController = null;
    setStreamingUI(false);
    renderMessages();
    scrollToBottom();
    el.exportMenuBtn.disabled = state.messages.length === 0;
    loadConversations(el.searchInput.value).catch(() => {});
  }
}

async function handleRegenerate(targetMessageId = null) {
  if (state.isStreaming || !state.activeConversation) return;
  if (!hasAnyApiKey()) {
    openSettingsModal();
    showToast("Add your Gemini API key to regenerate.", "error");
    return;
  }

  const convId = state.activeConversation.id;
  const settings = getActiveSettings();

  // Trim trailing model reply visually
  if (targetMessageId) {
    const idx = state.messages.findIndex((m) => m.id === targetMessageId);
    if (idx !== -1) state.messages = state.messages.slice(0, idx);
  } else {
    const lastUserIdx = [...state.messages].map((m) => m.role).lastIndexOf("user");
    if (lastUserIdx !== -1) state.messages = state.messages.slice(0, lastUserIdx + 1);
  }

  const placeholderMsg = {
    role: "model",
    content: "",
    isStreaming: true,
    isError: false,
  };
  state.messages.push(placeholderMsg);
  renderMessages();
  scrollToBottom(true);

  setStreamingUI(true);
  const controller = new AbortController();
  state.abortController = controller;

  try {
    const response = await apiFetch(`/api/conversations/${convId}/regenerate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        target_message_id: targetMessageId,
        model: settings.model,
        system_instruction: settings.system_instruction,
        temperature: settings.temperature,
        max_output_tokens: settings.max_output_tokens,
      }),
      signal: controller.signal,
    });
    await consumeSSEStream(response, placeholderMsg);
  } catch (err) {
    if (err.name === "AbortError") {
      placeholderMsg.isStreaming = false;
      if (!placeholderMsg.content) {
        state.messages = state.messages.filter((m) => m !== placeholderMsg);
      }
    } else {
      placeholderMsg.isStreaming = false;
      placeholderMsg.isError = true;
      placeholderMsg.content = err.message || "Failed to regenerate response.";
    }
  } finally {
    placeholderMsg.isStreaming = false;
    state.abortController = null;
    setStreamingUI(false);
    renderMessages();
    scrollToBottom();
    loadConversations(el.searchInput.value).catch(() => {});
  }
}

/* Settings Modal */
function openSettingsModal() {
  const s = getActiveSettings();
  el.apiKeyInput.value = getSessionApiKey();
  el.apiKeyInput.type = "password";
  el.toggleKeyVisBtn.textContent = "Show";
  el.keyFeedback.textContent = "";
  el.keyFeedback.className = "inline-feedback";

  populateModelSelects(s.model);
  el.customModelInput.value = "";
  el.systemInstructionInput.value = s.system_instruction || "";
  el.temperatureInput.value = String(s.temperature ?? 0.7);
  el.temperatureValue.textContent = Number(s.temperature ?? 0.7).toFixed(1);
  el.maxTokensInput.value = s.max_output_tokens ? String(s.max_output_tokens) : "";
  updateApiKeyUI();
  el.settingsModal.classList.remove("hidden");
}

function closeSettingsModal() {
  el.settingsModal.classList.add("hidden");
}

async function handleTestKey() {
  const typedKey = el.apiKeyInput.value.trim();
  if (typedKey) setSessionApiKey(typedKey);
  updateApiKeyUI();

  el.keyFeedback.textContent = "Testing...";
  el.keyFeedback.className = "inline-feedback";
  try {
    const data = await refreshModels({ strict: true });
    el.keyFeedback.textContent = data.message || "Key verified!";
    el.keyFeedback.className = "inline-feedback ok";
    showToast("Gemini API key verified.", "success");
  } catch (err) {
    el.keyFeedback.textContent = err.message;
    el.keyFeedback.className = "inline-feedback err";
  }
}

async function handleSaveSettings() {
  setSessionApiKey(el.apiKeyInput.value.trim());
  updateApiKeyUI();

  const customModel = el.customModelInput.value.trim();
  const chosenModel = customModel || el.settingsModelSelect.value || state.config.default_model;
  const sysInst = el.systemInstructionInput.value.trim();
  const temp = Number.parseFloat(el.temperatureInput.value);
  const rawMax = el.maxTokensInput.value.trim();
  const maxTokens = rawMax ? Math.max(1, Math.min(65536, Number.parseInt(rawMax, 10))) : null;

  state.draftSettings = {
    model: chosenModel,
    system_instruction: sysInst,
    temperature: Number.isFinite(temp) ? temp : 0.7,
    max_output_tokens: Number.isFinite(maxTokens) ? maxTokens : null,
  };

  if (state.activeConversation) {
    try {
      const res = await apiFetch(`/api/conversations/${state.activeConversation.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(state.draftSettings),
      });
      const data = await res.json();
      state.activeConversation = data.conversation;
    } catch (err) {
      showToast(err.message, "error");
      return;
    }
  }

  populateModelSelects(chosenModel);
  closeSettingsModal();
  showToast("Settings saved.", "success");

  if (hasAnyApiKey() && !state.modelsLive) {
    refreshModels({ strict: false }).catch(() => {});
  }
}

async function handleClearAllChats() {
  const confirmed = await openConfirm({
    title: "Clear all conversations?",
    message: "This permanently deletes every saved chat and uploaded file on disk.",
    confirmLabel: "Clear all",
  });
  if (!confirmed) return;

  try {
    await apiFetch("/api/conversations", { method: "DELETE" });
    startNewChat();
    await loadConversations("");
    el.searchInput.value = "";
    closeSettingsModal();
    showToast("All conversations cleared.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

/* Sidebar Responsive Helpers */
function isMobile() {
  return window.matchMedia("(max-width: 820px)").matches;
}

function toggleSidebar() {
  if (isMobile()) {
    el.appShell.classList.toggle("mobile-sidebar-open");
  } else {
    el.appShell.classList.toggle("sidebar-collapsed");
  }
}

function closeMobileSidebar() {
  el.appShell.classList.remove("mobile-sidebar-open");
}

/* Event Wiring */
function bindEvents() {
  el.brandBtn.addEventListener("click", startNewChat);
  el.newChatBtn.addEventListener("click", startNewChat);
  el.collapseSidebarBtn.addEventListener("click", toggleSidebar);
  el.openSidebarBtn.addEventListener("click", toggleSidebar);
  el.sidebarBackdrop.addEventListener("click", closeMobileSidebar);

  el.searchInput.addEventListener("input", () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => {
      loadConversations(el.searchInput.value).catch((err) => showToast(err.message, "error"));
    }, 180);
  });

  el.headerModelSelect.addEventListener("change", async () => {
    const chosen = el.headerModelSelect.value;
    state.draftSettings.model = chosen;
    if (state.activeConversation) {
      try {
        const res = await apiFetch(`/api/conversations/${state.activeConversation.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model: chosen }),
        });
        const data = await res.json();
        state.activeConversation = data.conversation;
      } catch (err) {
        showToast(err.message, "error");
      }
    }
  });

  el.exportMenuBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (!state.activeConversation) return;
    el.exportDropdown.classList.toggle("hidden");
  });

  el.exportDropdown.addEventListener("click", (e) => {
    const fmt = e.target?.dataset?.export;
    if (!fmt || !state.activeConversation) return;
    el.exportDropdown.classList.add("hidden");
    window.location.href = `/api/conversations/${state.activeConversation.id}/export?format=${fmt}`;
  });

  document.addEventListener("click", (e) => {
    if (!el.exportMenuWrap.contains(e.target)) {
      el.exportDropdown.classList.add("hidden");
    }
  });

  el.themeToggleBtn.addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    applyTheme(next);
  });

  el.openSettingsBtn.addEventListener("click", openSettingsModal);
  el.openSettingsFromSidebar.addEventListener("click", openSettingsModal);
  el.inlineKeyBtn.addEventListener("click", openSettingsModal);
  el.closeSettingsBtn.addEventListener("click", closeSettingsModal);
  el.cancelSettingsBtn.addEventListener("click", closeSettingsModal);
  el.saveSettingsBtn.addEventListener("click", handleSaveSettings);
  el.settingsModal.addEventListener("click", (e) => {
    if (e.target === el.settingsModal) closeSettingsModal();
  });

  el.toggleKeyVisBtn.addEventListener("click", () => {
    const hidden = el.apiKeyInput.type === "password";
    el.apiKeyInput.type = hidden ? "text" : "password";
    el.toggleKeyVisBtn.textContent = hidden ? "Hide" : "Show";
  });

  el.testKeyBtn.addEventListener("click", handleTestKey);
  el.clearSessionKeyBtn.addEventListener("click", () => {
    el.apiKeyInput.value = "";
    setSessionApiKey("");
    updateApiKeyUI();
    el.keyFeedback.textContent = "Cleared tab session key.";
    el.keyFeedback.className = "inline-feedback";
  });

  el.presetChips.addEventListener("click", (e) => {
    const preset = e.target?.dataset?.preset;
    if (preset && SYSTEM_PRESETS[preset]) {
      el.systemInstructionInput.value = SYSTEM_PRESETS[preset];
    }
  });

  el.temperatureInput.addEventListener("input", () => {
    el.temperatureValue.textContent = Number.parseFloat(el.temperatureInput.value).toFixed(1);
  });

  el.clearAllChatsBtn.addEventListener("click", handleClearAllChats);

  el.confirmCancelBtn.addEventListener("click", () => closeConfirm(false));
  el.confirmOkBtn.addEventListener("click", () => closeConfirm(true));
  el.confirmModal.addEventListener("click", (e) => {
    if (e.target === el.confirmModal) closeConfirm(false);
  });

  el.closeImageModalBtn.addEventListener("click", () => el.imageModal.classList.add("hidden"));
  el.imageModal.addEventListener("click", (e) => {
    if (e.target === el.imageModal) el.imageModal.classList.add("hidden");
  });

  el.attachBtn.addEventListener("click", () => el.fileInput.click());
  el.fileInput.addEventListener("change", () => uploadFiles(el.fileInput.files));
  el.cancelEditBtn.addEventListener("click", cancelEdit);

  // Drag & drop attachments over composer
  let dragDepth = 0;
  el.composerRegion.addEventListener("dragenter", (e) => {
    e.preventDefault();
    dragDepth++;
    el.dropOverlay.classList.remove("hidden");
  });
  el.composerRegion.addEventListener("dragover", (e) => e.preventDefault());
  el.composerRegion.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) el.dropOverlay.classList.add("hidden");
  });
  el.composerRegion.addEventListener("drop", (e) => {
    e.preventDefault();
    dragDepth = 0;
    el.dropOverlay.classList.add("hidden");
    uploadFiles(e.dataTransfer?.files);
  });

  el.messageInput.addEventListener("input", autoResizeTextarea);
  el.messageInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  });
  el.sendBtn.addEventListener("click", handleSend);

  // Event delegation for code block copy buttons
  el.messagesContainer.addEventListener("click", (e) => {
    const copyBtn = e.target.closest("[data-copy-code]");
    if (!copyBtn) return;
    const codeText = copyBtn.closest(".code-block")?.querySelector("pre code")?.textContent || "";
    copyText(codeText, copyBtn);
  });

  // Global shortcuts
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      startNewChat();
    } else if (e.key === "Escape") {
      if (!el.imageModal.classList.contains("hidden")) el.imageModal.classList.add("hidden");
      else if (!el.confirmModal.classList.contains("hidden")) closeConfirm(false);
      else if (!el.settingsModal.classList.contains("hidden")) closeSettingsModal();
    }
  });
}

async function init() {
  cacheElements();
  initTheme();
  bindEvents();
  renderMessages();

  try {
    const res = await apiFetch("/api/config");
    state.config = await res.json();
    state.draftSettings.model = state.config.default_model;
    state.draftSettings.system_instruction = state.config.default_system_instruction;
    updateApiKeyUI();
    populateModelSelects(state.config.default_model);
    await Promise.all([
      refreshModels({ strict: false }),
      loadConversations(""),
    ]);
  } catch (err) {
    showToast(`Failed to connect to backend: ${err.message}`, "error");
  }
}

init();
