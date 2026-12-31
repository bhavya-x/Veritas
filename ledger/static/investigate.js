// Investigation views. Only ctx.api talks to the server; source links always name a revision.
const QUESTIONS = [
  ['Who owns the dependency of Kestrel?', 'graph', 'Competing ownership claims'],
  ['What blocks Relay?', 'graph', 'An incoming claim'],
  ['violet folder', 'lexical', 'A phrase in a passage'],
];
const MODES = { graph: 'Graph', lexical: 'Text baseline' };
const PREDICATES = {
  DEPENDS_ON: 'depends on', OWNS: 'owns', BLOCKS: 'blocks', AFFECTS: 'affects',
  USES: 'uses', REPLACES: 'replaces',
};
const pad = value => String(value).padStart(2, '0');
const part = value => encodeURIComponent(String(value));
const passageUrl = c => `#source/${part(c.source_id)}/${part(c.revision_id)}/${part(c.passage_id)}`;
const predicate = step => PREDICATES[step.predicate] || step.predicate;
const revision = c => `Revision ${c.number} · passage ${c.ordinal}`;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}
function box(cls, ...children) {
  const node = el('div', cls);
  node.append(...children);
  return node;
}
function link(href, text, cls = 'inv-link') {
  const a = el('a', cls, text);
  a.href = href;
  return a;
}
function button(text, cls, action) {
  const b = el('button', cls, text);
  b.type = 'button';
  if (action) b.addEventListener('click', action);
  return b;
}
function label(text, input) {
  const l = el('label', 'inv-label', text);
  l.htmlFor = input.id;
  return l;
}
function tag(text, modifier = '') {
  return el('span', `inv-tag ${modifier}`, text);
}
function reviewTag(status) {
  return status === 'pending' ? tag('Pending review', 'inv-caution') : tag(status, 'inv-review');
}
function subhead(kicker, title, level = 'h2') {
  return box('inv-subhead', el('span', 'inv-kicker', kicker), el(level, 'inv-heading', title));
}
function notice(title, text, warning = false) {
  return box(`inv-notice${warning ? ' inv-warning' : ''}`, el('strong', '', title), el('p', '', text));
}
function live() {
  const node = el('p', 'inv-status');
  node.setAttribute('role', 'status');
  node.setAttribute('aria-atomic', 'true');
  return node;
}
function failure(target, title, error, retry) {
  const panel = notice(title, error instanceof Error ? error.message : 'The request could not be completed.', true);
  if (retry) panel.append(button('Try again', 'inv-button inv-secondary', retry));
  target.replaceChildren(panel);
}
function page(ctx, kind, code, title, description) {
  const root = el('section', `inv-page inv-page--${kind}`);
  const top = el('header', 'inv-masthead');
  const rail = box('inv-mastline', el('span', '', 'Operations register / Investigation'), el('span', '', code));
  top.append(rail, el('h1', 'inv-title', title), el('p', 'inv-deck', description));
  root.append(top);
  ctx.main.replaceChildren(root);
  return root;
}
// A newer submission on the same route also supersedes the old response.
function requests(ctx, root) {
  let version = 0;
  return () => {
    const mine = ++version;
    return () => mine === version && ctx.isCurrent() && root.parentNode === ctx.main;
  };
}
function refsText(text, citations) {
  const body = el('p', 'inv-answer-text');
  const refs = new Map(citations.map(c => [`[${c.ref}]`, c]));
  for (const word of text.split(/(\[E\d+\])/g)) {
    const c = refs.get(word);
    if (!c) body.append(document.createTextNode(word));
    else {
      const a = link(passageUrl(c), word, 'inv-ref');
      a.setAttribute('aria-label', `${word} ${c.title}, ${revision(c)}`);
      body.append(a);
    }
  }
  return body;
}
function sourceCard(c) {
  const entry = el('li', 'inv-citation');
  const a = link(passageUrl(c), null, 'inv-source-card');
  const head = box('inv-source-head', el('span', 'inv-code', c.ref || `Claim ${c.claim_id}`), el('strong', '', c.title));
  const ids = `${revision(c)} · source ${c.source_id} / rev ${c.revision_id} / p ${c.passage_id}`;
  a.append(head, el('span', 'inv-source-meta', ids), el('q', 'inv-quote', c.text));
  entry.append(a);
  if (c.reason) entry.append(el('p', 'inv-source-note', c.reason));
  if (c.status) entry.append(reviewTag(c.status));
  return entry;
}
function sources(citations) {
  const list = el('ul', 'inv-citations');
  for (const c of citations) list.append(sourceCard(c));
  return list;
}
// Left and right are travel order. The arrow always points to the authored object.
function edgeLine(step, reverse) {
  const line = box('inv-edge');
  const visual = box('inv-edge-visual',
    el('span', 'inv-station', reverse ? step.object : step.subject),
    el('span', 'inv-track', reverse ? `← ${predicate(step)}` : `${predicate(step)} →`),
    el('span', 'inv-station', reverse ? step.subject : step.object));
  visual.setAttribute('aria-hidden', 'true');
  line.append(visual, el('span', 'inv-sr', `${step.subject} ${predicate(step)} ${step.object}.`));
  return line;
}
function pathSheet(paths, citations) {
  const section = el('section', 'inv-sheet');
  section.append(subhead('Claim register', 'Evidence paths'), el('p', 'inv-note',
    'Read the hops in order. Each arrow points from the subject to the object of the authored claim.'));
  const refs = new Map(citations.map(c => [c.ref, c]));
  paths.forEach((p, index) => {
    const route = el('article', 'inv-path');
    const title = el('h3', 'inv-path-title');
    title.append(el('span', 'inv-code', `Path ${pad(index + 1)}`), el('span', '', `${p.anchor} to ${p.target}`));
    route.append(title);
    const hops = el('ol', 'inv-hops');
    p.steps.forEach((step, i) => {
      const incoming = step.direction === 'incoming';
      const hop = el('li', 'inv-hop');
      hop.append(box('inv-hop-label', el('span', 'inv-index', `Hop ${i + 1} · ${step.direction}`), reviewTag(step.status)), edgeLine(step, incoming));
      const c = refs.get(step.ref);
      if (c) hop.append(link(passageUrl(c), `[${step.ref}] ${c.title} · ${revision(c)}`, 'inv-step-link'));
      hops.append(hop);
    });
    route.append(hops);
    section.append(route);
  });
  return section;
}
function finding(result) {
  if (result.abstained) return tag('Abstained', 'inv-caution');
  return result.paths.length ? tag('Authored claims', 'inv-review') : tag('Source text only');
}
function answerBody(result) {
  const body = box('inv-answer-body', finding(result), refsText(result.answer, result.citations));
  if (!result.abstained && !result.paths.length) body.append(el('p', 'inv-note',
    'Lexical quotes are passages matched by wording. A quote does not establish a reviewed claim.'));
  return body;
}
function generationPanel(g, citations) {
  const panel = box('inv-model', el('h3', 'inv-minor-title', 'Local model selection'),
    el('p', 'inv-index', `${g.model} · ${g.status.replaceAll('_', ' ')}`), el('p', 'inv-note', g.detail));
  if (g.summary) panel.append(refsText(g.summary, citations));
  return panel;
}
function submitButton(text) {
  const b = button(text, 'inv-button inv-primary');
  b.type = 'submit';
  return b;
}
function modeField() {
  const group = el('fieldset', 'inv-modes');
  group.append(el('legend', 'inv-label', 'Retrieval mode'));
  for (const [value, text] of Object.entries(MODES)) {
    const radio = el('input');
    radio.type = 'radio';
    radio.name = 'mode';
    radio.value = value;
    radio.checked = value === 'graph';
    radio.id = `inv-${value}`;
    const description = el('span', 'inv-option-note', value === 'graph' ? 'Follow explicit claims' : 'Match passage wording');
    description.id = `${radio.id}-help`;
    radio.setAttribute('aria-describedby', description.id);
    const caption = label(text, radio);
    group.append(box('inv-mode-option', radio, box('inv-option-copy', caption, description)));
  }
  return group;
}
function requiredValue(input) {
  input.setCustomValidity(input.value.trim() ? '' : 'Enter a value before continuing.');
  return input.reportValidity();
}
async function queryDesk(ctx, prefill) {
  const root = page(ctx, 'search', 'Q / 01', 'Query desk',
    'Trace a question through authored claims, or check what the source passages actually say.');
  const begin = requests(ctx, root);
  const form = el('form', 'inv-form');
  const q = el('input', 'inv-input');
  q.id = 'inv-question';
  q.name = 'query';
  q.type = 'search';
  q.required = true;
  q.maxLength = 2048;
  q.value = prefill;
  q.placeholder = 'Question, entity, or passage wording';
  q.addEventListener('input', () => q.setCustomValidity(''));
  form.append(label('Question', q), q, modeField());
  const model = el('input');
  model.type = 'checkbox';
  if (ctx.session.model_configured) {
    model.id = 'inv-generate';
    form.append(box('inv-check', model, label('Use local model selection', model)));
  }
  const submit = submitButton('Run search');
  form.append(submit);
  const samples = el('aside', 'inv-samples');
  samples.append(subhead('From the dispatch file', 'Sample questions'));
  const samplesList = el('ul', 'inv-sample-list');
  QUESTIONS.forEach(([text, mode, hint], i) => {
    const b = button(text, 'inv-sample-button', () => setAndRun(text, mode));
    const row = el('li');
    row.append(el('span', 'inv-index', `${pad(i + 1)} / ${hint}`), b);
    samplesList.append(row);
  });
  samples.append(samplesList);
  const status = live();
  const results = el('div', 'inv-results');
  root.append(box('inv-workbench', form, samples), status, results);
  form.addEventListener('submit', e => { e.preventDefault(); run(); });

  function setAndRun(text, mode) {
    q.value = text;
    q.setCustomValidity('');
    form.elements.namedItem('mode').value = mode;
    return run();
  }
  async function run() {
    if (!ctx.isCurrent() || !requiredValue(q)) return;
    const current = begin();
    const query = q.value.trim();
    const mode = form.elements.namedItem('mode').value;
    submit.disabled = true;
    results.replaceChildren();
    results.setAttribute('aria-busy', 'true');
    status.textContent = `Searching the register in ${MODES[mode]} mode…`;
    try {
      const r = await ctx.api('/api/search', { json: {query, mode, generate: model.checked} });
      if (!current()) return;
      const sheet = el('section', 'inv-sheet');
      sheet.append(subhead(`${MODES[r.mode]} / Answer`, r.query), answerBody(r));
      if (r.generation) sheet.append(generationPanel(r.generation, r.citations));
      const other = r.mode === 'graph' ? 'lexical' : 'graph';
      sheet.append(button(`Run ${other === 'lexical' ? 'text baseline' : 'graph search'}`, 'inv-button inv-secondary', () => setAndRun(r.query, other)));
      results.append(sheet);
      if (r.paths.length) results.append(pathSheet(r.paths, r.citations));
      if (r.citations.length) {
        const evidence = el('section', 'inv-sheet');
        evidence.append(subhead(`${r.citations.length} cited ${r.citations.length === 1 ? 'passage' : 'passages'}`, 'Source citations'), sources(r.citations));
        results.append(evidence);
      }
      if (!r.abstained && r.citations.length) {
        const pin = button('Pin receipt', 'inv-button inv-primary');
        const pinState = live();
        const note = el('p', 'inv-note', 'Pinning runs a fresh search on the server and saves that offline answer with its evidence. Recent edits can change the snapshot. Model selections are not pinned.');
        note.id = 'inv-pin-note';
        pin.setAttribute('aria-describedby', note.id);
        pin.addEventListener('click', async () => {
          if (!current() || pin.disabled) return;
          pin.disabled = true;
          pinState.textContent = 'Running a fresh search and filing the receipt…';
          try {
            const receipt = await ctx.api('/api/receipts', { json: {query: r.query, mode: r.mode} });
            if (current()) ctx.navigate(`receipt/${part(receipt.id)}`);
          } catch (err) {
            if (!current()) return;
            pinState.textContent = `Receipt not filed: ${err.message}`;
            pin.disabled = false;
          }
        });
        results.append(box('inv-pin-panel', subhead('For handoff', 'File a receipt'), note, pin, pinState));
      }
      status.textContent = r.abstained ? 'Search complete. The register abstained.' : `Search complete. ${r.citations.length} cited ${r.citations.length === 1 ? 'passage' : 'passages'}.`;
    } catch (err) {
      if (!current()) return;
      status.textContent = 'Search failed.';
      failure(results, 'Could not search the register', err, () => setAndRun(query, mode));
    } finally {
      if (current()) { submit.disabled = false; results.removeAttribute('aria-busy'); }
    }
  }
  if (prefill.trim()) await run();
}

function impactLevel(depth, paths) {
  const group = el('section', 'inv-level');
  group.append(el('h3', 'inv-level-title', `Level ${pad(depth)}`));
  const branches = el('ul', 'inv-branches');
  for (const path of paths) {
    // The API gives one shortest path per destination. Its prefix has already
    // appeared at earlier levels; file only its final hop under this level.
    const step = path.steps[path.steps.length - 1];
    const incoming = step.predicate === 'DEPENDS_ON';
    const branch = el('li', 'inv-branch');
    const title = el('h4', 'inv-branch-title', `${step.from} to ${step.to}`);
    branch.append(title, edgeLine(step, incoming));
    const line = box('inv-hop-label', el('span', 'inv-index', incoming ? 'Impact follows the dependency in reverse' : 'Impact follows the claim forward'));
    for (const status of new Set(step.evidence.map(c => c.status))) line.append(reviewTag(status));
    branch.append(line);
    const details = el('details', 'inv-hop-evidence');
    const n = step.evidence.length;
    details.append(el('summary', '', `Hop evidence (${n}) · ${step.from} to ${step.to}`), sources(step.evidence));
    branch.append(details);
    branches.append(branch);
  }
  group.append(branches);
  return group;
}
function impactMap(r) {
  const sheet = el('section', 'inv-sheet');
  sheet.append(subhead(`Origin: ${r.entity} / Depth ${r.depth}`, 'Downstream trail'));
  const timeline = box('inv-timeline');
  const start = el('section', 'inv-level inv-origin');
  start.append(el('h3', 'inv-level-title', 'Level 00'), box('inv-branch', el('span', 'inv-index', 'Starting entity'), el('p', 'inv-branch-title', r.entity)));
  timeline.append(start);
  if (r.paths.length) {
    const levels = new Map();
    for (const p of r.paths) {
      if (!levels.has(p.depth)) levels.set(p.depth, []);
      levels.get(p.depth).push(p);
    }
    sheet.append(el('p', 'inv-note', 'One shortest route per downstream entity. Read levels from the starting entity outward; the arrow on each hop shows the authored claim.'));
    for (const [depth, paths] of [...levels].sort(([a], [b]) => a - b)) timeline.append(impactLevel(depth, paths));
    sheet.append(timeline);
  } else {
    sheet.append(timeline, r.depth === 0
      ? notice('At the starting entity', 'Depth 0 includes no hops. Choose a greater depth to trace downstream effects.')
      : notice('No downstream trail found', 'Check the entity name or try a different starting entity. Only current, non-rejected blocks, affects, and dependency claims can carry impact.'));
  }
  return sheet;
}
async function impactDesk(ctx, prefill) {
  const root = page(ctx, 'impact', 'T / 02', 'Impact trail',
    'Follow a disruption downstream. Blocks and affects run forward; a dependency carries impact back to the entity that relies on it.');
  const begin = requests(ctx, root);
  const form = el('form', 'inv-impact-form');
  const entity = el('input', 'inv-input');
  entity.type = 'text';
  entity.id = 'inv-entity';
  entity.name = 'entity';
  entity.value = prefill || 'INC-042';
  entity.required = true;
  entity.addEventListener('input', () => entity.setCustomValidity(''));
  const examples = el('datalist');
  examples.id = 'inv-seed-examples';
  for (const seed of ['INC-042', 'Relay', 'Flint', 'Tideboard', 'INC-057', 'Copper Index']) {
    const option = el('option');
    option.value = seed;
    examples.append(option);
  }
  entity.setAttribute('list', examples.id);
  const depth = el('select', 'inv-select');
  depth.id = 'inv-depth';
  depth.name = 'depth';
  for (let i = 0; i <= 8; ++i) {
    const option = el('option', '', `${i} ${i === 1 ? 'hop' : 'hops'}`);
    option.value = String(i);
    depth.append(option);
  }
  depth.value = '3';
  const submit = submitButton('Trace impact');
  form.append(box('inv-field', label('Starting entity', entity), entity, examples),
    box('inv-field', label('Depth', depth), depth), submit);
  const status = live();
  const results = el('div', 'inv-results');
  root.append(form, status, results);
  form.addEventListener('submit', e => { e.preventDefault(); run(); });
  async function run() {
    if (!ctx.isCurrent() || !requiredValue(entity)) return;
    const current = begin();
    const name = entity.value.trim();
    const hops = depth.value;
    results.replaceChildren();
    results.setAttribute('aria-busy', 'true');
    status.textContent = `Tracing impact from ${name}…`;
    submit.disabled = true;
    try {
      const r = await ctx.api(`/api/impact?${new URLSearchParams({entity: name, depth: hops})}`);
      if (!current()) return;
      results.append(impactMap(r));
      status.textContent = `Trace complete. ${r.impacted.length} downstream ${r.impacted.length === 1 ? 'entity' : 'entities'} within ${r.depth} ${r.depth === 1 ? 'hop' : 'hops'}.`;
    } catch (err) {
      if (!current()) return;
      status.textContent = 'Impact trace failed.';
      failure(results, 'Could not trace impact', err, run);
    } finally {
      if (current()) { submit.disabled = false; results.removeAttribute('aria-busy'); }
    }
  }
  await run();
}

function filedTime(iso) {
  const date = new Date(iso);
  const text = Number.isNaN(date.getTime()) ? iso : date.toISOString().slice(0, 19).replace('T', ' ') + ' UTC';
  const t = el('time', 'inv-time', text);
  t.dateTime = iso;
  return t;
}
async function readRegister(ctx, root, path, pending, errorTitle, display) {
  const begin = requests(ctx, root);
  const status = live();
  const content = el('div', 'inv-results');
  root.append(status, content);
  async function load() {
    if (!ctx.isCurrent()) return;
    const current = begin();
    content.replaceChildren();
    content.setAttribute('aria-busy', 'true');
    status.textContent = pending;
    try {
      const data = await ctx.api(path);
      if (!current()) return;
      display(data, content);
      status.textContent = '';
    } catch (err) {
      if (!current()) return;
      status.textContent = errorTitle + '.';
      failure(content, errorTitle, err, load);
    } finally {
      if (current()) content.removeAttribute('aria-busy');
    }
  }
  await load();
}
async function receiptIndex(ctx) {
  const root = page(ctx, 'receipts', 'R / Index', 'Receipts',
    'A filing register of pinned answers. Open a receipt to compare its original evidence with the current record.');
  await readRegister(ctx, root, '/api/receipts', 'Opening the receipt register…', 'Could not load receipts', ({receipts}, content) => {
    if (!receipts.length) {
      const empty = notice('No receipts filed', 'Run a search with cited evidence, then choose Pin receipt to file an answer here.');
      empty.append(link('#search', 'Open query desk'));
      content.append(empty);
      return;
    }
    const sheet = el('section', 'inv-sheet');
    sheet.append(subhead(`${receipts.length} on file`, 'Filed receipts'));
    const list = el('ol', 'inv-register');
    for (const r of receipts) {
      const row = el('li');
      const a = link(`#receipt/${part(r.id)}`, null, 'inv-record');
      a.append(el('span', 'inv-code', `Receipt ${r.id}`), box('inv-record-body',
        el('strong', 'inv-record-title', r.query), box('inv-record-meta', el('span', '', MODES[r.mode]), filedTime(r.created_at))),
        el('span', 'inv-record-open', 'Open →'));
      row.append(a);
      list.append(row);
    }
    sheet.append(list);
    content.append(sheet);
  });
}
function receiptColumn(result, title, description) {
  const col = el('section', 'inv-comparison-col');
  col.append(subhead(MODES[result.mode], title), el('p', 'inv-note', description), answerBody(result));
  if (result.citations.length) col.append(el('h3', 'inv-minor-title', 'Cited evidence'), sources(result.citations));
  return col;
}
function downloadOriginal(receipt) {
  // Explicit allowlist: drift.current and review-time observations are not the handoff.
  const {id, query, mode, created_at, result} = receipt;
  const json = JSON.stringify({id, query, mode, created_at, result}, null, 2) + '\n';
  const url = URL.createObjectURL(new Blob([json], {type: 'application/json'}));
  const a = el('a');
  a.href = url;
  a.download = `receipt-${id}-original.json`;
  a.hidden = true;
  try {
    document.body.append(a);
    a.click();
  } finally {
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
async function receiptDetail(ctx, id) {
  const valid = /^[1-9]\d*$/.test(id || '');
  const root = page(ctx, 'receipt', 'R / Report', valid ? `Receipt ${id}` : 'Receipt',
    'A pinned search record, checked against the ledger when this report was opened.');
  root.append(link('#receipts', '← All receipts', 'inv-link inv-back inv-no-print'));
  if (!valid) {
    root.append(notice('Receipt number required', 'Open a record from the receipts index.', true));
    return;
  }
  await readRegister(ctx, root, `/api/receipts/${id}`, 'Checking the receipt against current evidence…', 'Could not open receipt', (r, content) => {
    const changed = r.drift.status === 'changed';
    const docket = el('section', 'inv-sheet');
    docket.append(subhead('Filed question', r.query), box('inv-record-meta', tag(MODES[r.mode]), el('span', '', 'Pinned'), filedTime(r.created_at)));
    const drift = el('section', `inv-drift${changed ? ' inv-warning' : ''}`);
    drift.append(box('inv-hop-label', el('h2', 'inv-minor-title', 'Evidence drift'), tag(changed ? 'Changed' : 'Unchanged', changed ? 'inv-caution' : 'inv-review')));
    if (r.drift.reasons.length) {
      const reasons = el('ul', 'inv-reasons');
      for (const reason of r.drift.reasons) reasons.append(el('li', '', reason));
      drift.append(reasons);
    } else drift.append(el('p', 'inv-note', 'The fresh search found no evidence drift from the pinned record.'));
    const actionStatus = live();
    const actions = box('inv-actions inv-no-print', button('Download original JSON', 'inv-button inv-secondary', () => {
      try { downloadOriginal(r); actionStatus.textContent = 'Original receipt prepared for download.'; }
      catch (err) { actionStatus.textContent = `Could not prepare the download: ${err.message}`; }
    }), button('Print report', 'inv-button inv-secondary', () => window.print()), actionStatus);
    content.append(docket, drift, actions, box('inv-comparison',
      receiptColumn(r.result, 'Original answer', 'Snapshot at filing. Citations open the pinned revisions.'),
      receiptColumn(r.drift.current, 'Current answer', 'Fresh search at inspection. Citations open the revisions used for this comparison.')));
  });
}

export async function investigate(routeSegments, ctx) {
  if (!ctx.isCurrent()) return;
  const [view, ...tail] = routeSegments;
  // Accept decoded shell segments, and also bare segments from a hash split.
  const raw = window.location.hash.slice(1).split('/').slice(1);
  const prefill = tail.map((segment, i) => {
    if (segment !== raw[i]) return segment;
    try { return decodeURIComponent(segment); } catch { return segment; }
  }).join('/');
  switch (view) {
    case 'search': return queryDesk(ctx, prefill);
    case 'impact': return impactDesk(ctx, prefill);
    case 'receipts': return receiptIndex(ctx);
    case 'receipt': return receiptDetail(ctx, tail[0]);
  }
}
