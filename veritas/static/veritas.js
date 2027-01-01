// Veritas: small, dependency-free behaviours. Everything works without JavaScript except the drawer and live progress.
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];

  // ---- source drawer: a marker opens the original with the passage highlighted
  const drawer = $("#drawer"), scrim = $("#scrim"), body = $("#drawer-body");
  function openDrawer(html) {
    body.innerHTML = html; drawer.classList.add("open"); scrim.classList.add("open"); drawer.setAttribute("aria-hidden", "false");
    const hit = $(".passage.hit", body); if (hit) hit.scrollIntoView({ block: "center" });
    $("#drawer-close").focus();
  }
  function closeDrawer() { drawer.classList.remove("open"); scrim.classList.remove("open"); drawer.setAttribute("aria-hidden", "true"); }
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("a[data-ref]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || window.innerWidth < 640) return;
    e.preventDefault();
    const [sid, pid] = a.dataset.ref.split(":");
    const r = await fetch(`/source/${sid}?p=${pid}&frag=1`, { headers: { accept: "text/html" } });
    openDrawer(await r.text());
  });
  scrim && scrim.addEventListener("click", closeDrawer);
  $("#drawer-close") && $("#drawer-close").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
  const hash = location.hash && $(location.hash); if (hash && hash.classList.contains("passage")) hash.scrollIntoView({ block: "center" });

  // ---- review queue: one keystroke each
  const cards = $$(".rv");
  if (cards.length) {
    let i = 0;
    const focus = (n) => { cards.forEach((c) => c.removeAttribute("aria-current")); i = Math.max(0, Math.min(cards.length - 1, n)); cards[i].setAttribute("aria-current", "true"); cards[i].scrollIntoView({ block: "nearest" }); };
    focus(0);
    document.addEventListener("keydown", async (e) => {
      if (e.target.matches("input, textarea, select") || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "j") return focus(i + 1);
      if (e.key === "k") return focus(i - 1);
      const btn = $(`[data-key="${e.key}"]`, cards[i]);
      if (!btn) return;
      e.preventDefault();
      if (btn.tagName === "A") { location.href = btn.href; return; }
      const form = btn.closest("form");
      const res = await fetch(form.action, { method: "POST", body: new FormData(form), headers: { accept: "application/json" } });
      if (res.ok) {
        const done = cards[i]; done.style.opacity = ".35"; done.querySelectorAll("button").forEach((b) => (b.disabled = true));
        if (btn.dataset.key === "s") { focus(i + 1); return; }
        setTimeout(() => { done.remove(); cards.splice(i, 1); if (!cards.length) location.reload(); else focus(i); }, 180);
      }
    });
  }

  // ---- import progress
  const job = $("#job");
  if (job && !["done", "failed"].includes(job.dataset.status)) {
    const tick = async () => {
      const r = await fetch(`/api/jobs/${job.dataset.job}`); const j = await r.json();
      $("#bar").style.width = (j.total ? Math.round((100 * j.progress) / j.total) : 3) + "%";
      $("#job-line").textContent = `${j.progress} of ${j.total || "…"} items`;
      if (j.status === "done" || j.status === "failed") location.reload(); else setTimeout(tick, 700);
    };
    setTimeout(tick, 500);
  }

  // ---- copy context: a short dated brief for any chatbot
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-copy-context]");
    if (!b) return;
    e.preventDefault();
    let r = await fetch(`/api/context/${b.dataset.copyContext}`); let j = await r.json();
    if (j.can_include_core && confirm("Include Core material (budget, sponsor terms, contacts)? Only paste it somewhere the committee trusts.\n\nOK = include Core · Cancel = leave it out")) {
      r = await fetch(`/api/context/${b.dataset.copyContext}?core=1`); j = await r.json();
    }
    await navigator.clipboard.writeText(j.text);
    const old = b.textContent; b.textContent = j.includes_core ? "Copied, with Core material" : "Copied";
    setTimeout(() => (b.textContent = old), 2200);
  });

  // ---- drop zone
  const drop = $("#drop");
  if (drop) {
    ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, () => drop.classList.remove("over")));
    drop.addEventListener("drop", (e) => { e.preventDefault(); $("#files").files = e.dataTransfer.files; drop.submit(); });
  }

  // ---- wiki sidebar on phones
  const st = $("#side-toggle"), side = $("#side");
  if (st && side && window.innerWidth < 860) { st.style.display = "inline-flex"; st.addEventListener("click", () => side.classList.toggle("open")); }

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
})();
