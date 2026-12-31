import {investigate} from './investigate.js';

const main = document.getElementById('workspace');
const nav = [...document.querySelectorAll('[data-nav]')];
const deskNames = {desk:'Overview', sources:'Sources', source:'Source record', search:'Search', impact:'Impact', receipts:'Receipts', receipt:'Receipt'};
let session, openingSession, epoch = 0, flash = null;

// Source titles, passages and API messages are always inserted as text nodes.
function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children.filter(child => child !== null && child !== undefined));
  return node;
}
function link(text, href, className = 'text-link') {
  const node = el('a', className, text);
  node.href = href;
  return node;
}
function button(text, className = 'button', action) {
  const node = el('button', className, text);
  node.type = 'button';
  if (action) node.addEventListener('click', action);
  return node;
}
function icon(name) {
  const paths = {
    plus:'M12 5v14M5 12h14', arrow:'M4 12h15m-6-6 6 6-6 6', back:'M20 12H5m6-6-6 6 6 6',
    search:'M16 16l5 5M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0',
    fork:'M4 5h4l8 14h4M4 19h4l8-14h4', jump:'M5 18 18 5M8 5h10v10',
    file:'M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6',
    impact:'M3 16h5l6-9h7M8 16h13', clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M12 7v6h4',
  };
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  for (const [key, value] of Object.entries({viewBox:'0 0 24 24', width:16, height:16, fill:'none', stroke:'currentColor', 'stroke-width':1.6, 'stroke-linecap':'round', 'stroke-linejoin':'round', 'aria-hidden':'true', focusable:'false'})) svg.setAttribute(key, value);
  const path = document.createElementNS(ns, 'path');
  path.setAttribute('d', paths[name]); svg.append(path); return svg;
}
function actionLink(text, href, glyph, cls = 'button') {
  const a = link(text, href, cls);
  if (glyph) a.prepend(icon(glyph));
  return a;
}
const mono = text => el('span', 'mono', text);
const pad = n => String(n).padStart(2, '0');
const rev = n => `r.${pad(n)}`;
const sourceURL = (id, rid, pid) => '#' + ['source', id, rid, pid].filter(x => x != null).map(x => encodeURIComponent(x)).join('/');
const idPattern = /^[1-9]\d{0,18}$/;
const navigate = route => { location.hash = route; };
const addSource = () => actionLink('Add source', '#sources/new', 'plus', 'button primary');
const sectionTitle = (title, action) => el('div', 'section-head', el('h2', '', title), action);
function title(text) { document.title = `${text} · Veritas / Evidence Ledger`; }
function head(kicker, heading, actions = null, description = '') {
  return el('header', 'page-head', el('div', 'head-copy', el('div','eyebrow', kicker), el('h1', '', heading), description ? el('p','head-note',description) : null), actions);
}
function blank(heading, message, action) {
  return el('div','state-panel',el('h3','',heading),el('p','muted',message),action);
}
function status(text, warning = false) {
  const node = el('p', warning ? 'notice warning' : 'notice', text);
  node.setAttribute('role', warning ? 'alert' : 'status'); return node;
}
const dateFmt = new Intl.DateTimeFormat('en-GB', {day:'2-digit', month:'short', year:'numeric', timeZone:'UTC'});
const timeFmt = new Intl.DateTimeFormat('en-GB', {hour:'2-digit', minute:'2-digit', timeZone:'UTC'});
function stamp(iso, withTime = false) {
  const d = new Date(iso);
  if (Number.isNaN(d.valueOf())) return el('span','date','Date unavailable');
  const time = el('time','date',dateFmt.format(d) + (withTime ? ` · ${timeFmt.format(d)}` : ''));
  time.dateTime = iso; time.title = d.toISOString(); return time;
}
function stateLabel(value) {
  return el('span', `claim-state ${['approved','rejected','pending'].includes(value) ? value : ''}`, value);
}
async function api(path, options = {}) {
  if (typeof path !== 'string' || !path.startsWith('/api/') || new URL(path, location.origin).origin !== location.origin) throw new Error('Expected a local API path.');
  const {json, ...init} = options;
  init.headers = new Headers(init.headers);
  if (json !== undefined) {
    init.method ??= 'POST';
    init.headers.set('Content-Type','application/json'); init.body = JSON.stringify(json);
  }
  if (!['GET','HEAD','OPTIONS'].includes((init.method || 'GET').toUpperCase())) {
    // Refresh an expired session on the operator's next request. Never replay a write.
    const local = session || await getSession();
    if (!local?.csrf) throw new Error('Reopen the register to start a local session.');
    init.headers.set('X-Veritas-CSRF', local.csrf);
  }
  init.credentials = 'same-origin'; init.mode = 'same-origin';
  let response;
  try { response = await fetch(path, init); }
  catch (error) { if (error.name === 'AbortError') throw error; throw new Error('The local register could not be reached. Check the connection and retry.'); }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(data?.error || `Request failed (${response.status}).`);
    error.status = response.status; error.data = data;
    if (response.status === 403) { session = null; openingSession = null; }
    throw error;
  }
  if (data === null) throw new Error('The register returned an unreadable response.');
  return data;
}
async function getSession() {
  if (session) return session;
  openingSession ??= api('/api/session').then(value => { session = value; return session; }).finally(() => { openingSession = null; });
  return openingSession;
}
function countStrip(counts) {
  const strip = el('dl','count-strip');
  for (const [key,label] of [['sources','Source files'],['passages','Passages'],['claims','Claims'],['pending','Pending review'],['conflicts','Ownership conflicts']]) {
    strip.append(el('div', `stat ${['pending','conflicts'].includes(key) && counts[key] ? 'review-stat' : ''}`, el('dt','',label), el('dd','',String(counts[key]))));
  }
  return strip;
}

// Two parallel sidings meeting the main line. The diagram is ornament, not data.
function junction() {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  for (const [k,v] of Object.entries({viewBox:'0 0 126 48',class:'junction','aria-hidden':'true',focusable:'false'})) svg.setAttribute(k,v);
  for (const d of ['M4 9h38c12 0 20 27 35 27h45','M4 36h42c11 0 18-18 31-18h45','M4 13h36c12 0 21 27 36 27h46','M4 40h43c11 0 18-18 31-18h44']) {
    const p = document.createElementNS(ns,'path'); p.setAttribute('d',d); svg.append(p);
  }
  return svg;
}
function evidenceCard(claim, letter) {
  const href = sourceURL(claim.source_id,claim.revision_id,claim.passage_id);
  const citation = link(`${claim.source_key} / ${rev(claim.number)} / ¶${pad(claim.ordinal)}`, href, 'citation');
  citation.title = claim.title;
  const open = link('Open passage',href,'text-link arrow-link'); open.append(icon('arrow'));
  open.setAttribute('aria-label',`Open passage ${claim.ordinal} in ${claim.source_key}, revision ${claim.number}`);
  return el('article','evidence-card',el('div','evidence-id',el('span','letter',letter),citation),el('blockquote','passage-quote',claim.text),el('div','evidence-foot',stateLabel(claim.status),open));
}
function caseFile(conflicts) {
  const section = el('section','case-file'); section.setAttribute('aria-label','Ownership review');
  function display(index) {
    const current = conflicts[index];
    const rubric = el('span','case-rubric',icon('fork'), 'Case file',el('span','case-rule'), 'Contested ownership');
    if (!current) {
      section.classList.add('clear-file');
      section.replaceChildren(el('div','case-heading',el('div','',el('div','case-rubric',icon('fork'),'Ownership review'),el('h2','','No contested ownership'),el('p','case-note','When current passages name different owners for the same entity, their evidence appears here.')),junction()));
      return;
    }
    const picker = el('div','case-pick');
    if (conflicts.length > 1) {
      const select = el('select','compact-select'); select.setAttribute('aria-label','Select contested ownership case');
      conflicts.forEach((c,i) => { const opt = el('option','',c.object); opt.value = String(i); select.append(opt); });
      select.value = String(index); select.addEventListener('change', () => {display(Number(select.value)); section.querySelector('select')?.focus();}); picker.append(select);
    } else picker.append(junction());
    const shown = [], seen = new Set();
    for (const c of current.claims) {
      const k = c.subject.replace(/[A-Z]/g, l => l.toLowerCase());
      if (!seen.has(k) && shown.length < 2) { seen.add(k); shown.push(c); }
    }
    const extras = current.claims.filter(c => !shown.includes(c));
    section.replaceChildren(el('div','case-heading',el('div','',rubric,el('h2','','Who owns ',el('em','',current.object),'?')),picker),el('div','evidence-pair',...shown.map((c,i) => evidenceCard(c,i === 0 ? 'A' : 'B'))));
    if (extras.length) {
      const more = el('details','more-evidence',el('summary','',`Other supporting passages (${extras.length})`));
      for (const c of extras) more.append(el('p','',link(`${c.subject} · ${c.source_key} / ${rev(c.number)} / ¶${pad(c.ordinal)}`,sourceURL(c.source_id,c.revision_id,c.passage_id))));
      section.append(more);
    }
  }
  display(0); return section;
}
function sourceTable(rows, name) {
  const header = el('tr','');
  for (const label of ['File key','Document','Revision','Last filed (UTC)']) { const th = el('th','',label); th.scope = 'col'; header.append(th); }
  const tbody = el('tbody','');
  for (const s of rows) {
    const href = sourceURL(s.id,s.current_revision);
    tbody.append(el('tr','',el('td','file-key',link(s.source_key,href,'key-link')),el('td','doc-title',link(s.title,href,'doc-link')),el('td','file-rev',rev(s.number)),el('td','file-date',stamp(s.updated_at))));
  }
  return el('table','source-table',el('caption','sr-only',name),el('thead','',header),tbody);
}
function auditLog(events, recent) {
  const keys = new Map(recent.map(s => [s.id,s]));
  const rail = el('section','audit-panel',el('div','rail-rubric',icon('clock'),el('span','eyebrow','Change log')),sectionTitle('Audit timeline',el('span','micro','UTC')));
  if (!events.length) { rail.append(el('p','muted','No changes recorded. Filing a source or changing a review decision adds an entry.')); return rail; }
  function eventsList(rows) {
    const list = el('ol','audit-events');
    for (const event of rows) {
      const source = keys.get(event.source_id), isReview = event.action === 'review';
      const name = source?.source_key || `Source ${event.source_id}`;
      const ref = source?.current_revision === event.revision_id ? rev(source.number) : `rev ID ${event.revision_id}`;
      const a = link(`${name} / ${ref}`,sourceURL(event.source_id,event.revision_id),'audit-ref');
      list.append(el('li',isReview ? 'review-event' : '',el('div','audit-time',stamp(event.created_at,true)),el('strong','audit-title',isReview ? `Claim ${event.new_status}` : 'Revision filed'),a,el('div','audit-by',isReview ? `#${event.claim_id} · ${event.old_status} → ${event.new_status} · ${event.actor}` : `By ${event.actor}`)));
    }
    return list;
  }
  rail.append(eventsList(events.slice(0,3)));
  if (events.length > 3) rail.append(el('details','audit-more',el('summary','',`Earlier entries (${events.length - 3})`),eventsList(events.slice(3))));
  return rail;
}
function workbench() {
  const item = (text, href, glyph) => { const a = link(text,href,'work-link'); a.prepend(icon(glyph)); a.append(icon('arrow')); return a; };
  return el('section','workbench',el('h2','eyebrow','Investigate the register'),item('Search evidence','#search','search'),item('Trace impact','#impact','impact'));
}
async function overview(ctx) {
  const data = await api('/api/overview'); if (!ctx.isCurrent()) return;
  const actions = el('div','actions',addSource());
  const all = link('View register', '#sources', 'text-link arrow-link'); all.append(icon('arrow'));
  const recent = el('section','recent',sectionTitle('Recent documents',all));
  recent.append(data.recent_sources.length ? sourceTable(data.recent_sources.slice(0,6),'Recently filed source revisions') : blank('No source files yet','Paste a document or import a file to start the register.',addSource()));
  main.replaceChildren(head('Operations register / 01', 'Register overview', actions), countStrip(data.counts),el('div','desk-grid',el('div','desk-lead',caseFile(data.conflicts),recent),el('aside','desk-rail',auditLog(data.audit,data.recent_sources),workbench())));
}
async function sources(ctx) {
  const data = await api('/api/sources'); if (!ctx.isCurrent()) return;
  const actions = el('div','actions',actionLink('Import file','#sources/import','file'),addSource());
  const list = el('div','register-result');
  const input = el('input','filter-input'); input.type = 'search'; input.id = 'source-filter'; input.placeholder = 'File key or document title';
  const label = el('label','field-label','Filter sources'); label.htmlFor = input.id;
  const count = el('span','micro'); count.setAttribute('aria-live','polite');
  const toolbar = el('div','list-toolbar',el('div','',label,input),count);
  function filter() {
    const q = input.value.trim().toLowerCase();
    const rows = data.sources.filter(s => `${s.source_key} ${s.title}`.toLowerCase().includes(q));
    count.textContent = `${rows.length} ${rows.length === 1 ? 'source' : 'sources'}`;
    list.replaceChildren(rows.length ? sourceTable(rows,'Source register') : data.sources.length ? blank('No matching sources','Try a different file key or title.',button('Clear filter','button',() => {input.value = ''; filter(); input.focus();})) : blank('No source files yet','Add your first document to preserve its passages and review its claims.',addSource()));
  }
  input.addEventListener('input',filter); filter();
  main.replaceChildren(head('Operations register / 02','Source register',actions,'File keys identify documents across revisions.'),toolbar,list);
}

function triple(fact) {
  return el('span','triple',el('strong','',fact.subject),el('span','predicate',fact.predicate),el('strong','',fact.object));
}
function deltaSection(data) {
  const box = el('section','delta-section',el('div','eyebrow','Extracted claims'),el('h2','','Revision delta'),el('p','muted',data.revision.number > 1 ? `Compared with ${rev(data.revision.number - 1)}.` : 'First revision. All extracted claims are new.'));
  for (const [label,rows] of [['Added',data.delta.added],['Retired',data.delta.removed]]) {
    const details = el('details','delta-list',el('summary','',label,' ',el('span','mono',`(${rows.length})`)));
    details.append(rows.length ? el('ul','fact-list',...rows.map(f => el('li','',triple(f)))) : el('p','muted',`No ${label.toLowerCase()} claims.`));
    box.append(details);
  }
  return box;
}
function fieldLabel(text,control,cls = 'field-label') {
  const lab = el('label',cls,text); lab.htmlFor = control.id; return lab;
}
function sourceRail(data, pid) {
  const {revision:r,source:s} = data;
  const select = el('select',''); select.id = 'revision-select';
  for (const v of data.revisions) {
    const opt = el('option','',`${rev(v.number)}${v.id === s.current_revision ? ' · Current' : ' · Historical'}`); opt.value = String(v.id); select.append(opt);
  }
  select.value = String(r.id); select.addEventListener('change',() => navigate(sourceURL(s.id,select.value)));
  const rail = el('aside','detail-rail',el('div','eyebrow','File reference'),el('h2','rail-title',s.source_key),fieldLabel('Revision',select),select);
  const facts = el('dl','record-meta');
  for (const [label,value] of [['Filed (UTC)',stamp(r.created_at,true)],['Filed by',r.actor],['Revision ID',`#${r.id}`],['Passages',String(data.passages.length)],['Claims',String(data.claims.length)]]) facts.append(el('div','',el('dt','',label),el('dd','',value)));
  rail.append(facts);
  if (data.passages.length) {
    const jump = el('select',''); jump.id = 'passage-jump';
    const none = el('option','','Select a passage'); none.value = ''; jump.append(none);
    for (const p of data.passages) { const opt = el('option','',`¶${pad(p.ordinal)} · ${p.text.trim().slice(0,54)}`); opt.value = String(p.id); jump.append(opt); }
    jump.value = pid || ''; jump.addEventListener('change',() => { if (jump.value) navigate(sourceURL(s.id,r.id,jump.value)); });
    rail.append(fieldLabel('Jump to passage',jump),jump);
  }
  rail.append(deltaSection(data)); return rail;
}
function claimRow(claim, data, current, ctx) {
  const row = el('div','claim-row');
  const badge = stateLabel(claim.status), feedback = el('div','claim-feedback');
  const ref = el('span','micro',`Claim ${claim.id}`);
  const buttons = el('div','review-actions'); buttons.setAttribute('role','group'); buttons.setAttribute('aria-label',`Review claim ${claim.id}`);
  row.append(el('div','claim-heading',ref,badge),el('div','claim-body',triple(claim),current ? buttons : null),feedback);
  if (!current) return row;
  let saving = false;
  const approve = button('Approve','button small',() => decide('approved')), reject = button('Reject','button small reject',() => decide('rejected'));
  buttons.append(approve,reject);
  function sync() { approve.disabled = saving || claim.status === 'approved'; reject.disabled = saving || claim.status === 'rejected'; }
  async function decide(next) {
    if (saving || !ctx.isCurrent() || claim.status === next) return;
    saving = true; sync(); feedback.replaceChildren(status('Recording decision…'));
    try {
      const fresh = await api(`/api/sources/${data.source.id}`); if (!ctx.isCurrent()) return;
      if (fresh.source.current_revision !== data.revision.id) {
        const note = status('This revision is no longer current. ',true); note.append(link('Open current revision',sourceURL(data.source.id,fresh.source.current_revision)));
        for (const b of main.querySelectorAll('.review-actions button')) b.disabled = true;
        feedback.replaceChildren(note); return;
      }
      if (fresh.claims.find(c => c.id === claim.id)?.status !== claim.status) {
        const note = status('Another review changed this claim. ',true); note.append(button('Reload revision','link-button',() => renderRoute())); feedback.replaceChildren(note); return;
      }
      const old = claim.status;
      await getSession(); if (!ctx.isCurrent()) return;
      const result = await api(`/api/claims/${claim.id}/review`,{json:{status:next,expected_status:old}});
      if (!ctx.isCurrent()) return;
      claim.status = result.status;
      badge.className = `claim-state ${result.status}`; badge.textContent = result.status;
      feedback.replaceChildren(status(`Review recorded: ${old} → ${result.status}.`));
      saving = false; sync(); (next === 'approved' ? reject : approve).focus({preventScroll:true});
    } catch (error) {
      if (!ctx.isCurrent()) return;
      saving = false; sync(); const note = status(`${error.message} `,true);
      note.append(button('Retry review','link-button',() => decide(next))); feedback.replaceChildren(note);
    }
  }
  sync(); return row;
}
function focusPassage(pid) {
  const target = document.getElementById(`passage-${pid}`);
  if (target) { target.focus({preventScroll:true}); target.scrollIntoView({block:'start'}); }
}
async function sourceDetail(ctx,sid,rid,pid) {
  const data = await api(`/api/sources/${sid}${rid ? `?revision=${rid}` : ''}`); if (!ctx.isCurrent()) return;
  const {source:s,revision:r} = data, current = s.current_revision === r.id;
  title(`${s.source_key} / ${rev(r.number)}`);
  const back = actionLink('Source register','#sources','back','back-link');
  const actions = el('div','actions',current ? link('Edit source',`#source/${s.id}/edit`,'button primary') : link('Open current revision',sourceURL(s.id,s.current_revision),'button'));
  const header = head(`Source register / ${s.source_key}`, r.title,actions);
  const groups = new Map();
  for (const c of data.claims) { if (!groups.has(c.passage_id)) groups.set(c.passage_id,[]); groups.get(c.passage_id).push(c); }
  const reader = el('section','reader',sectionTitle('Source passages',el('span','micro',`${rev(r.number)} / ${current ? 'Current' : 'Historical'}`)));
  if (!current) reader.append(status('Historical revision. Review decisions and edits are available on the current revision only.'));
  if (pid && !data.passages.some(p => String(p.id) === pid)) reader.append(status('This passage does not belong to the selected revision. Choose a passage from this record.',true));
  for (const p of data.passages) {
    const chosen = String(p.id) === pid;
    const a = link(`¶${pad(p.ordinal)}`,sourceURL(s.id,r.id,p.id),'para-link'); a.setAttribute('aria-label',`Link to passage ${p.ordinal}`);
    const entry = el('article',`passage${chosen ? ' selected' : ''}`,el('div','passage-meta',a,el('span','micro',`Chars ${p.start}–${p.end}`),chosen ? el('span','passage-marker','Cited passage') : null),el('p','passage-text',p.text));
    entry.id = `passage-${p.id}`; entry.tabIndex = -1; entry.setAttribute('aria-label',`Passage ${p.ordinal}`);
    const claims = groups.get(p.id) || [];
    if (claims.length) entry.append(el('div','claim-list',...claims.map(c => claimRow(c,data,current,ctx))));
    reader.append(entry);
  }
  if (!data.passages.length) reader.append(blank('No passages in this revision','The original document text is available below.'));
  reader.append(el('details','raw-record',el('summary','','Original document text'),el('pre','',data.body),el('p','fingerprint','SHA-256 · ',mono(r.fingerprint))));
  main.replaceChildren(back,header,el('div','detail-grid',sourceRail(data,pid),reader));
  if (pid) requestAnimationFrame(() => { if (ctx.isCurrent()) focusPassage(pid); });
}
function textInput(id, max, value = '') {
  const input = el('input',''); input.id = id; input.name = id; input.type = 'text'; input.required = true; input.maxLength = max; input.value = value;
  return input;
}
function field(text,control,hint = '') {
  const wrapper = el('div','field',fieldLabel(text,control),control);
  if (hint) { const help = el('p','field-hint',hint); help.id = `${control.id}-hint`; control.setAttribute('aria-describedby',help.id); wrapper.append(help); }
  return wrapper;
}
async function filing(ctx, mode, sid = null) {
  const edit = mode === 'edit', importing = mode === 'import';
  const data = edit ? await api(`/api/sources/${sid}`) : null; if (!ctx.isCurrent()) return;
  const backTo = data ? sourceURL(data.source.id,data.revision.id) : '#sources';
  const heading = edit ? 'Edit source' : importing ? 'Import file' : 'Add source'; title(heading);
  const back = actionLink(edit ? 'Source record' : 'Source register',backTo,'back','back-link');
  const key = textInput('file-key',128,data?.source.source_key); key.placeholder = 'e.g. OPS-143';
  if (edit) key.readOnly = true;
  const docTitle = textInput('document-title',256,data?.revision.title); docTitle.placeholder = 'Document title as filed';
  const body = el('textarea',''); body.id = 'document-text'; body.name = 'body'; body.maxLength = 120000; body.rows = 12; body.required = true; body.value = data?.body || '';
  const file = el('input','file-input'); file.type = 'file'; file.id = 'source-file'; file.name = 'file'; file.required = true;
  file.accept = ctx.session.pdf_supported ? '.txt,.md,.eml,.pdf' : '.txt,.md,.eml';
  const submit = button(edit ? 'Save revision' : importing ? 'Import file' : 'Create source','button primary'); submit.type = 'submit';
  const feedback = el('div','form-feedback');
  const tabs = el('nav','form-tabs',link('Paste text','#sources/new','form-tab'),link('Import file','#sources/import','form-tab')); tabs.setAttribute('aria-label','Filing method'); tabs.children[importing ? 1 : 0].setAttribute('aria-current','page');
  const form = el('form','filing-form',el('div','field-pair',field('File key',key,edit ? 'The key stays with every revision.' : 'A stable identifier for this document.'),field('Document title',docTitle)),importing ? field('Source file',file,`Accepted: ${file.accept.split(',').join(', ')}. Maximum 4 MiB.`) : field('Document text',body,'Separate passages with a blank line. Maximum 120,000 characters.'),feedback,el('div','actions',submit,link('Cancel',backTo,'button')));
  const guide = el('aside','filing-guide',el('div','eyebrow','Filing notes'),el('h2','',edit ? 'A new revision' : importing ? 'File intake' : 'A new source'));
  guide.append(el('p','',edit ? `You are editing ${data.source.source_key} from ${rev(data.revision.number)}. A changed body creates a revision. Earlier text and citation links stay available.` : importing ? 'Import a UTF-8 text or Markdown document, or a plain-text email. An existing file key adds a revision to that source.' : 'Paste the document as written. Veritas keeps the original text and assigns each passage a permanent citation. Use a new key to open a file.'),el('p','muted',importing ? (ctx.session.pdf_supported ? 'Text-based PDF import is available in this session. Encrypted PDFs are not supported.' : 'PDF import is unavailable in this session.') : edit ? 'If another operator files a revision first, your draft stays here for comparison.' : 'Claims start as pending. Approve or reject them in the source record.'));
  if (importing) guide.append(el('p','muted','Emails must be single-part text/plain with no encoded attachments. Re-importing identical text does not add a revision.'));
  let saving = false;
  form.addEventListener('submit',async event => {
    event.preventDefault(); if (saving || !ctx.isCurrent()) return;
    const fileKey = key.value.trim(), name = docTitle.value.trim();
    if (!fileKey || !name || (!importing && !body.value.trim())) { feedback.replaceChildren(status('Enter a file key, document title and non-empty text or file.',true)); return; }
    const upload = file.files?.[0];
    if (importing && (!upload || !file.accept.split(',').some(ext => upload.name.toLowerCase().endsWith(ext)) || upload.size > 4 * 1024 * 1024)) { feedback.replaceChildren(status('Choose one of the accepted file types, no larger than 4 MiB.',true)); return; }
    saving = true; submit.disabled = true;
    // Freeze the submitted draft until the server confirms which revision was filed.
    for (const control of [key,docTitle,body,file]) control.disabled = true;
    form.setAttribute('aria-busy','true'); feedback.replaceChildren(status('Filing document…'));
    try {
      await getSession(); if (!ctx.isCurrent()) return;
      let result;
      if (importing) {
        const payload = new FormData(); payload.append('key',fileKey); payload.append('title',name); payload.append('file',upload);
        result = await api('/api/import',{method:'POST',body:payload});
      } else {
        result = await api('/api/sources',{json:{key:fileKey,title:name,body:body.value,expected_head:edit ? data.revision.id : 0}});
      }
      if (!ctx.isCurrent()) return;
      const dest = sourceURL(result.source_id,result.revision_id);
      flash = {dest,message:result.changed ? `Filed ${fileKey} / ${rev(result.number)}.` : `The text matches ${rev(result.number)}. No new revision was filed; the registered title is unchanged.`};
      navigate(dest);
    } catch (error) {
      if (!ctx.isCurrent()) return;
      let msg = error.message;
      if (error.status === 409) msg = edit ? 'The source changed after you opened it. Your draft has not been filed. Compare it with the current revision before saving.' : 'This file key already exists. Choose an unused key or edit the current source.';
      else if (error.status === 413) msg = 'The document exceeds the size limit. Shorten the text or choose a smaller file.';
      else if (importing && [400,415].includes(error.status)) msg = 'The file could not be imported. Check its type, encoding and content, then try again.';
      const err = status(msg,true);
      if (error.status === 409) { const a = link(edit ? 'Compare current revision (new tab)' : 'Open register (new tab)',edit ? sourceURL(sid) : '#sources'); a.target = '_blank'; a.rel = 'noopener'; err.append(' ',a); }
      else { err.append(' ',button('Retry','link-button',() => form.requestSubmit())); }
      feedback.replaceChildren(err);
    } finally {
      saving = false; form.removeAttribute('aria-busy'); submit.disabled = false;
      for (const control of [key,docTitle,body,file]) control.disabled = false;
    }
  });
  main.replaceChildren(back,head('Source register / Filing desk',heading),el('div','filing-grid',el('section','filing-page',edit ? null : tabs,form),guide));
}

async function renderRoute() {
  const ticket = ++epoch, raw = location.hash;
  const isCurrent = () => epoch === ticket && location.hash === raw;
  const segments = (raw.slice(1) || 'desk').split('/');
  const [page,a,b,c] = segments;
  const selectedNav = page === 'source' ? 'sources' : page === 'receipt' ? 'receipts' : page;
  for (const item of nav) {
    if (item.dataset.nav === selectedNav) item.setAttribute('aria-current','page'); else item.removeAttribute('aria-current');
  }
  title(deskNames[page] || 'Unknown page');
  main.setAttribute('aria-busy','true'); main.replaceChildren(el('div','state-panel loading','Reading the register…'));
  if (ticket > 1) { main.focus({preventScroll:true}); window.scrollTo(0,0); }
  try {
    const local = await getSession(); if (!isCurrent()) return;
    const ctx = {main,api,session:local,navigate,isCurrent};
    if (page === 'desk' && !a) await overview(ctx);
    else if (page === 'sources' && segments.length === 1) await sources(ctx);
    else if (page === 'sources' && segments.length === 2 && ['new','import'].includes(a)) await filing(ctx,a);
    else if (page === 'source' && idPattern.test(a) && b === 'edit' && segments.length === 3) await filing(ctx,'edit',a);
    else if (page === 'source' && segments.length <= 4 && idPattern.test(a) && (b === undefined || idPattern.test(b)) && (c === undefined || idPattern.test(c))) await sourceDetail(ctx,a,b,c);
    else if (['search','impact','receipts','receipt'].includes(page)) await investigate(segments,ctx);
    else { title('Page not found'); main.replaceChildren(head('Route index','Page not found'),blank('Unrecognized register link','Check the address or return to the desk.',link('Return to overview','#desk','button primary'))); }
    if (isCurrent() && flash?.dest === raw) { main.insertBefore(status(flash.message), main.querySelector('.page-head')?.nextSibling || main.firstChild); flash = null; }
  } catch (error) {
    if (!isCurrent()) return;
    title('Register unavailable');
    main.replaceChildren(head('Register notice',error.status === 404 ? 'Record not found' : 'Unable to open the register'),blank(error.status === 404 ? 'No record at this address' : 'The request did not complete',error.status === 404 ? 'The source or revision is not in this register. Check the link or browse the source files.' : error.message,el('div','actions',button('Retry','button primary',() => renderRoute()),link('Source register','#sources','button'))));
  } finally { if (isCurrent()) main.removeAttribute('aria-busy'); }
}
document.querySelector('.skip-link').addEventListener('click',event => {event.preventDefault(); main.focus();});
document.addEventListener('click',event => {
  if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
  const a = event.target.closest?.('a[href^="#source/"]');
  if (a?.hash === location.hash && a?.hash.split('/').length === 4) { event.preventDefault(); focusPassage(a.hash.split('/')[3]); }
});
window.addEventListener('hashchange',renderRoute);
void renderRoute();
