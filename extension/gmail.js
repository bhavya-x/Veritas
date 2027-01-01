// Veritas in Gmail. Runs only after the member switched on "Help me in Gmail".
// Reads only the draft being written: `??` recall, and a quiet check before sending.
(() => {
  if (window.__veritas) return;
  window.__veritas = true;
  const send = (msg) => new Promise((res) => chrome.runtime.sendMessage(msg, res));
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const isBody = (el) => el && el.nodeType === 1 && el.isContentEditable && (el.getAttribute("g_editable") === "true" || el.getAttribute("role") === "textbox");
  const bodyOf = (el) => { while (el && !isBody(el)) el = el.parentElement; return el; };
  const composeOf = (el) => { let c = el; while (c && c !== document.body) { if (c.querySelector && findSend(c)) return c; c = c.parentElement; } return document; };
  const isSend = (el) => { const b = el && el.closest && el.closest('[role="button"]'); if (!b) return null; const t = (b.getAttribute("data-tooltip") || b.getAttribute("aria-label") || ""); return /^(Send|भेजें|पाठवा)\b/i.test(t) ? b : null; };
  const findSend = (root) => [...root.querySelectorAll('[role="button"]')].find((b) => isSend(b));
  const subjectOf = (c) => (c.querySelector('input[name="subjectbox"]') || {}).value || "";
  const recipientsOf = (c) => [...new Set([...c.querySelectorAll("[email]")].map((e) => e.getAttribute("email")).filter(Boolean))];

  // ------------------------------------------------ ?? recall
  let pop = null;
  function closePop() { if (pop) { pop.remove(); pop = null; } }
  function textBeforeCaret(body) {
    const sel = getSelection(); if (!sel.rangeCount) return "";
    const r = sel.getRangeAt(0).cloneRange(); r.collapse(true);
    const pre = document.createRange(); pre.selectNodeContents(body); pre.setEnd(r.endContainer, r.endOffset);
    return pre.toString();
  }
  async function recall(body) {
    const before = textBeforeCaret(body);
    if (!before.endsWith("??")) return;
    const sel = getSelection(); const caret = sel.getRangeAt(0).getBoundingClientRect();
    closePop();
    pop = document.createElement("div"); pop.className = "veritas-pop"; pop.setAttribute("role", "listbox");
    pop.innerHTML = `<div class="vp-head">Veritas · looking…</div>`;
    pop.style.left = Math.max(8, Math.min(caret.left, innerWidth - 380)) + "px";
    pop.style.top = (caret.bottom + 6 + scrollY) + "px";
    document.body.appendChild(pop);
    const r = await send({ type: "recall", text: before, subject: subjectOf(composeOf(body)) });
    if (!pop) return;
    if (!r.ok) { pop.innerHTML = `<div class="vp-head">Veritas</div><div class="vp-none">${esc(r.error)}</div>`; return; }
    const d = r.data;
    if (!d.found) { pop.innerHTML = `<div class="vp-head">Veritas</div><div class="vp-none">Nothing in the memory for “${esc(d.query)}”. Keep typing, or press Esc.</div>`; return; }
    pop.innerHTML = `<div class="vp-head">Veritas · “${esc(d.query)}”</div>` + d.options.map((o, i) => `
      <button class="vp-opt" data-i="${i}" role="option">
        <span class="vp-v">${esc(o.insert)}</span>
        <span class="vp-l">${esc(o.attribute)}${o.subject ? " · " + esc(o.subject) : ""}${o.disputed ? ' <b class="vp-d">Disputed</b>' : ""}</span>
        <span class="vp-s">${esc(o.source)} · ${esc(o.date)}${o.said ? " · " + esc(o.said) + " said" : ""} · <a href="${esc(o.url)}" target="_blank">source</a></span>
      </button>`).join("") + `<div class="vp-foot">Click to insert · Esc to close</div>`;
    pop.querySelectorAll(".vp-opt").forEach((b) => b.addEventListener("mousedown", (e) => {
      if (e.target.closest("a")) return;
      e.preventDefault();
      insert(body, d.options[+b.dataset.i].insert);
    }));
  }
  function insert(body, value) {
    body.focus();
    const sel = getSelection(); const r = sel.getRangeAt(0);
    const node = r.endContainer, off = r.endOffset;
    if (node.nodeType === 3 && off >= 2 && node.textContent.slice(off - 2, off) === "??") {
      const del = document.createRange(); del.setStart(node, off - 2); del.setEnd(node, off);
      sel.removeAllRanges(); sel.addRange(del);
    }
    document.execCommand("insertText", false, value);
    closePop();
  }
  document.addEventListener("input", (e) => {
    const body = bodyOf(e.target); if (!body) return;
    recall(body);
    suggest(body);
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePop(); }, true);
  document.addEventListener("mousedown", (e) => { if (pop && !pop.contains(e.target)) closePop(); }, true);

  let t = null;
  async function suggest(body) {
    clearTimeout(t);
    t = setTimeout(async () => {
      const s = (await send({ type: "settings" })).data;
      if (s && s.suggest) send({ type: "draft", text: body.innerText.slice(-1500) });
    }, 1500);
  }

  // ------------------------------------------------ quiet check before sending
  const cleared = new WeakMap();
  const sig = (c) => (c.querySelector('[g_editable="true"]') || {}).innerText + "|" + recipientsOf(c).join(",");
  async function check(c, btn) {
    const body = c.querySelector('[g_editable="true"], [contenteditable="true"][role="textbox"]');
    if (!body) return true;
    const r = await send({ type: "check", body: body.innerText, subject: subjectOf(c), recipients: recipientsOf(c) });
    if (!r.ok || r.data.ok) return true;
    showWarnings(c, body, btn, r.data.warnings);
    return false;
  }
  function showWarnings(c, body, btn, warnings) {
    c.querySelectorAll(".veritas-check").forEach((x) => x.remove());
    const box = document.createElement("div"); box.className = "veritas-check"; box.setAttribute("role", "alert");
    box.innerHTML = `<div class="vc-head">Veritas noticed before sending</div>` +
      warnings.map((w) => `<div class="vc-w ${w.kind}"><b>${w.kind === "restricted" ? "Restricted" : "Differs from the record"}</b> ${esc(w.message)} <a href="${esc(w.url)}" target="_blank">source</a></div>`).join("") +
      `<div class="vc-actions"><button class="vc-edit">Edit</button><button class="vc-send">Send anyway</button></div>`;
    body.parentElement.insertBefore(box, body);
    box.querySelector(".vc-edit").addEventListener("click", () => { box.remove(); body.focus(); });
    box.querySelector(".vc-send").addEventListener("click", () => { cleared.set(c, sig(c)); box.remove(); clickSend(btn); });
  }
  function clickSend(btn) {
    for (const type of ["mousedown", "mouseup", "click"]) btn.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
  }
  async function intercept(e, btn) {
    const c = composeOf(btn);
    if (cleared.get(c) === sig(c)) return;          // already checked, unchanged: let Gmail send
    e.preventDefault(); e.stopImmediatePropagation();
    if (c.__veritasChecking) return;
    c.__veritasChecking = true;
    try {
      if (await check(c, btn)) { cleared.set(c, sig(c)); clickSend(btn); }
    } finally { c.__veritasChecking = false; }
  }
  for (const type of ["mousedown", "click"]) {
    document.addEventListener(type, (e) => { const b = isSend(e.target); if (b) intercept(e, b); }, true);
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      const body = bodyOf(e.target); if (!body) return;
      const b = findSend(composeOf(body)); if (b) intercept(e, b);
    }
  }, true);
})();
