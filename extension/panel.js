const $ = (s) => document.querySelector(s);
const send = (msg) => new Promise((res) => chrome.runtime.sendMessage(msg, res));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const LEVEL = { club: "Club", team: "Team", core: "Core", personal: "Personal" };
const STATUS = { new: "New", confirmed: "Confirmed", disputed: "Disputed", replaced: "Replaced" };

async function boot() {
  const s = (await send({ type: "settings" })).data;
  $("#gmail").checked = s.gmail; $("#suggest").checked = s.suggest;
  if (!s.url || !s.token) { $("#connect").hidden = false; $("#url").value = s.url || ""; return; }
  const me = await send({ type: "me" });
  if (!me.ok) { $("#connect").hidden = false; $("#url").value = s.url; $("#connect-err").textContent = me.error; return; }
  $("#club").textContent = me.data.club; $("#who").textContent = `${me.data.name} · ${me.data.role}`;
  $("#main").hidden = false; $("#q").focus();
  const { pendingSelection } = await chrome.storage.session.get("pendingSelection");
  if (pendingSelection) { await chrome.storage.session.remove("pendingSelection"); ask("", pendingSelection); }
}

$("#save").addEventListener("click", async () => {
  const url = $("#url").value.trim().replace(/\/$/, ""), token = $("#token").value.trim();
  $("#connect-err").textContent = "";
  try {
    const origin = new URL(url).origin + "/*";
    const ok = await chrome.permissions.request({ origins: [origin] });
    if (!ok) { $("#connect-err").textContent = "The panel needs permission to reach your club's address."; return; }
  } catch { $("#connect-err").textContent = "That address does not look right."; return; }
  await chrome.storage.local.set({ url, token });
  location.reload();
});
$("#disconnect").addEventListener("click", async () => { await chrome.storage.local.set({ token: "" }); location.reload(); });

$("#gmail").addEventListener("change", async (e) => {
  if (e.target.checked) {
    const ok = await chrome.permissions.request({ origins: ["https://mail.google.com/*"] });
    if (!ok) { e.target.checked = false; return; }
  }
  await chrome.storage.local.set({ gmail: e.target.checked });
});
$("#suggest").addEventListener("change", (e) => chrome.storage.local.set({ suggest: e.target.checked }));

$("#ask").addEventListener("submit", (e) => { e.preventDefault(); ask($("#q").value, ""); });
$("#use-sel").addEventListener("click", async () => {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  try {
    const [r] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: () => String(getSelection()) });
    if (!r.result.trim()) { render({ error: "Select some text on the page first." }); return; }
    ask($("#q").value, r.result);
  } catch {
    render({ error: "This page can't be read from the panel. Right-click the selection and choose “Ask Veritas”." });
  }
});
$("#ctx").addEventListener("click", async () => {
  const topic = prompt("Brief about which event, sponsor, team or person?");
  if (!topic) return;
  let r = await send({ type: "context", topic });
  if (!r.ok || !r.data.found) { render({ error: "Nothing in the memory about that." }); return; }
  await navigator.clipboard.writeText(r.data.text);
  $("#out").innerHTML = `<div class="card"><strong>Copied a brief about ${esc(r.data.title)}.</strong>
    <p class="muted">Dated, filtered to your role${r.data.left_out ? `, ${r.data.left_out} restricted item(s) left out` : ""}. Paste it into any chatbot.</p>
    <pre style="white-space:pre-wrap;font-size:12px;max-height:240px;overflow:auto">${esc(r.data.text)}</pre></div>`;
});

async function ask(q, selection) {
  $("#sel").hidden = !selection; $("#sel").textContent = selection;
  $("#out").innerHTML = `<p class="muted">Looking…</p>`;
  const r = await send({ type: "ask", q, selection });
  render(r.ok ? r.data : { error: r.error });
}

function render(a) {
  if (a.error) { $("#out").innerHTML = `<p class="err">${esc(a.error)}</p>`; return; }
  let h = `<div class="card">`;
  if (a.mode === "fact") {
    h += `<h2>${esc(a.label)}${a.values[0].subject ? " · " + esc(a.values[0].subject) : ""}</h2>`;
    if (a.disputed) h += `<p><span class="tag disputed">Disputed</span> The sources disagree.</p>`;
    for (const x of a.values) {
      h += `<div class="value ${a.disputed ? "disputed" : ""}"><div class="v">${esc(x.value)}</div>
        <div class="quote">${esc(x.quote)}</div>
        <div class="src"><a href="${esc(x.url)}" target="_blank">${esc(x.source)}</a> · ${esc(x.date)}${x.said ? " · " + esc(x.said) + " said" : ""}${x.support > 1 ? ` · ${x.support} sources agree` : ""}</div>
        <div class="src"><span class="tag ${x.status}">${STATUS[x.status]}</span><span class="tag ${x.level}">${LEVEL[x.level]}</span>${x.confirmed ? "Confirmed " + esc(x.confirmed) : "Not yet confirmed"}</div></div>`;
    }
    if (a.model && a.text) h += `<p style="margin-top:10px">${esc(a.text)} <span class="muted">(model summary of the sources above)</span></p>`;
  } else if (a.mode === "passages") {
    h += `<p>${esc(a.text)}</p>`;
    for (const p of a.passages) h += `<div class="value"><div class="quote">${esc(p.text)}</div><div class="src"><a href="${esc(p.url)}" target="_blank">${esc(p.source)}</a> · ${esc(p.date)} <span class="tag ${p.level}">${LEVEL[p.level]}</span></div></div>`;
  } else {
    h += `<p>${esc(a.text)}</p><p class="muted">Someone can answer it, and the answer will be remembered.</p>`;
  }
  h += `</div>`;
  if (a.ask && a.ask.length) h += `<p class="src">People who probably know: ${a.ask.map((p) => esc(p.name)).join(", ")}. Ask them from the web app.</p>`;
  $("#out").innerHTML = h;
}

// Suggestions while typing: only when switched on; the Gmail script sends the draft here.
chrome.storage.onChanged.addListener(async (c, area) => {
  if (area !== "session" || !c.draft || !$("#suggest").checked) return;
  const text = c.draft.newValue || "";
  if (text.length < 20) return;
  const r = await send({ type: "ask", q: text.slice(-300), selection: "" });
  if (r.ok && r.data.mode === "fact") {
    $("#draft").hidden = false;
    $("#draft-out").innerHTML = r.data.values.map((x) => `<div class="value"><strong>${esc(r.data.label)}:</strong> ${esc(x.value)}<div class="src"><a href="${esc(x.url)}" target="_blank">${esc(x.source)}</a> · ${esc(x.date)}</div></div>`).join("");
  }
});
boot();
