// Veritas panel: background worker. Talks to the club's Veritas server with the member's own token.
chrome.runtime.onInstalled.addListener(() => {
  chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  chrome.contextMenus.create({ id: "veritas-ask", title: "Ask Veritas about “%s”", contexts: ["selection"] });
  syncGmail();
});
chrome.runtime.onStartup.addListener(syncGmail);

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (info.menuItemId !== "veritas-ask") return;
  await chrome.storage.session.set({ pendingSelection: info.selectionText || "" });
  chrome.sidePanel.open({ windowId: tab.windowId });
});

async function settings() {
  const s = await chrome.storage.local.get({ url: "", token: "", gmail: false, suggest: false });
  s.url = (s.url || "").replace(/\/$/, "");
  return s;
}

async function call(path, body) {
  const s = await settings();
  if (!s.url || !s.token) throw new Error("Open the panel and connect to your club first.");
  const r = await fetch(s.url + path, {
    method: body ? "POST" : "GET",
    headers: { authorization: "Bearer " + s.token, "content-type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "Veritas answered " + r.status);
  return j;
}

// Gmail help runs only after the member switches it on (and grants access to mail.google.com).
async function syncGmail() {
  const s = await settings();
  const existing = await chrome.scripting.getRegisteredContentScripts({ ids: ["veritas-gmail"] }).catch(() => []);
  const granted = await chrome.permissions.contains({ origins: ["https://mail.google.com/*"] });
  if (s.gmail && granted && !existing.length) {
    await chrome.scripting.registerContentScripts([{ id: "veritas-gmail", matches: ["https://mail.google.com/*"],
      js: ["gmail.js"], css: ["gmail.css"], runAt: "document_idle" }]);
  } else if ((!s.gmail || !granted) && existing.length) {
    await chrome.scripting.unregisterContentScripts({ ids: ["veritas-gmail"] });
  }
}
chrome.storage.onChanged.addListener((c) => { if (c.gmail) syncGmail(); });

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  (async () => {
    try {
      if (msg.type === "recall") reply({ ok: true, data: await call("/api/ext/recall", { text: msg.text, subject: msg.subject }) });
      else if (msg.type === "check") reply({ ok: true, data: await call("/api/ext/check", { body: msg.body, subject: msg.subject, recipients: msg.recipients }) });
      else if (msg.type === "ask") reply({ ok: true, data: await call("/api/ext/ask", { q: msg.q, selection: msg.selection }) });
      else if (msg.type === "context") reply({ ok: true, data: await call("/api/ext/context?topic=" + encodeURIComponent(msg.topic) + (msg.core ? "&core=1" : "")) });
      else if (msg.type === "me") reply({ ok: true, data: await call("/api/ext/me") });
      else if (msg.type === "settings") reply({ ok: true, data: await settings() });
      else if (msg.type === "draft") { await chrome.storage.session.set({ draft: msg.text }); reply({ ok: true }); }
    } catch (e) {
      reply({ ok: false, error: e.message });
    }
  })();
  return true;
});
