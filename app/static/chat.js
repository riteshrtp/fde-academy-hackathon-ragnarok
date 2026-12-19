const ROLE_LABELS = {
  customer: "Customer",
  claims_executive: "Claims executive",
  claims_manager: "Claims manager",
};

const state = {
  user: null,
  conversations: [],
  currentId: null,
};

const els = {
  name: document.getElementById("user-name"),
  role: document.getElementById("user-role"),
  list: document.getElementById("chat-list"),
  thread: document.getElementById("thread"),
  title: document.getElementById("thread-title"),
  placeholder: document.getElementById("placeholder"),
  form: document.getElementById("composer"),
  question: document.getElementById("question"),
  send: document.getElementById("send"),
  newChat: document.getElementById("new-chat"),
};

async function api(path, options = {}) {
  const res = await fetch(path, { credentials: "same-origin", ...options });
  if (res.status === 401) {
    window.location.href = "/login";
    throw new Error("signed out");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || data.error || "Request failed");
  }
  return data;
}

function formatWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function renderList() {
  els.list.innerHTML = "";
  if (!state.conversations.length) {
    const empty = document.createElement("p");
    empty.className = "empty-list";
    empty.textContent = "No earlier chats yet.";
    els.list.appendChild(empty);
    return;
  }
  for (const conv of state.conversations) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chat-item" + (conv.id === state.currentId ? " active" : "");
    btn.innerHTML = `<span class="title"></span><span class="when"></span>`;
    btn.querySelector(".title").textContent = conv.title || "New chat";
    btn.querySelector(".when").textContent = formatWhen(conv.updated_at);
    btn.addEventListener("click", () => openConversation(conv.id));
    els.list.appendChild(btn);
  }
}

function bubble(message) {
  const el = document.createElement("article");
  el.className = "bubble " + message.sender + (message.refused ? " refused" : "");
  el.textContent = message.content || "";
  if (message.sender === "assistant" && message.sources && message.sources.length) {
    const src = document.createElement("div");
    src.className = "sources";
    src.textContent = "Sources: " + message.sources.join(" · ");
    el.appendChild(src);
  }
  return el;
}

function showPlaceholder(text) {
  els.thread.innerHTML = "";
  const p = document.createElement("p");
  p.className = "placeholder";
  p.id = "placeholder";
  p.textContent = text;
  els.thread.appendChild(p);
}

function renderMessages(messages) {
  els.thread.innerHTML = "";
  if (!messages.length) {
    showPlaceholder("Ask a claims question to begin this chat.");
    return;
  }
  for (const message of messages) {
    els.thread.appendChild(bubble(message));
  }
  els.thread.scrollTop = els.thread.scrollHeight;
}

async function refreshConversations() {
  const data = await api("/api/conversations");
  state.conversations = data.conversations || [];
  renderList();
}

async function openConversation(id) {
  const data = await api("/api/conversations/" + encodeURIComponent(id));
  state.currentId = data.conversation.id;
  els.title.textContent = data.conversation.title || "Chat";
  renderMessages(data.messages || []);
  renderList();
}

function startNewChat() {
  state.currentId = null;
  els.title.textContent = "New chat";
  showPlaceholder("Ask a claims question to begin this chat.");
  renderList();
  els.question.focus();
}

async function boot() {
  state.user = await api("/api/me");
  els.name.textContent = state.user.full_name || state.user.id;
  els.role.textContent = (ROLE_LABELS[state.user.role] || state.user.role) + " · " + state.user.id;
  await refreshConversations();
  if (state.conversations.length) {
    await openConversation(state.conversations[0].id);
  } else {
    startNewChat();
  }
}

els.newChat.addEventListener("click", startNewChat);

els.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = els.question.value.trim();
  if (!question) return;
  els.send.disabled = true;
  els.question.value = "";
  if (!els.thread.querySelector(".bubble")) {
    els.thread.innerHTML = "";
  }
  els.thread.appendChild(bubble({ sender: "user", content: question }));
  const pending = bubble({ sender: "assistant", content: "Looking that up…" });
  els.thread.appendChild(pending);
  els.thread.scrollTop = els.thread.scrollHeight;
  try {
    const data = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, conversation_id: state.currentId }),
    });
    state.currentId = data.conversation.id;
    els.title.textContent = data.conversation.title || question;
    pending.replaceWith(bubble(data.assistant_message));
    await refreshConversations();
  } catch (err) {
    pending.textContent = err.message || "The assistant could not answer just now.";
  } finally {
    els.send.disabled = false;
    els.question.focus();
    els.thread.scrollTop = els.thread.scrollHeight;
  }
});

els.question.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    els.form.requestSubmit();
  }
});

boot().catch(() => {
  window.location.href = "/login";
});
