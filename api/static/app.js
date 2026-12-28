import { $, LOGO, api, applyTheme, checkPage, esc, icon, medSig, medTitle, pct, plural, sampleBlob, setting, tag, truthText, verdict } from './common.js';
import { FIELD_LABEL, FOOD, docState, finalValues, flagged, isCrossedOut, lineState, modelWrong, prefill, stats, summaryPages, toCsv, validate } from './logic.js';
import { ROLES, dose, explain } from './roles.js';
import { mountViewer } from './viewer.js';

/* ---------- Workspace: kept in this browser's IndexedDB, nowhere else ---------- */
let db = null, docs = [], health = null, samples = [], rules = { medicines: {}, thresholds: {} }, results = null, labSamples = [];
const channel = 'BroadcastChannel' in window ? new BroadcastChannel('mandu') : null;
const req = (r) => new Promise((ok, no) => { r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error); });
const store = (mode) => db.transaction('docs', mode).objectStore('docs');
async function openDb() {
  const r = indexedDB.open('mandu-check', 1);
  r.onupgradeneeded = () => r.result.createObjectStore('docs', { keyPath: 'id' });
  db = await req(r);
}
async function loadDocs() { if (db) docs = (await req(store('readonly').getAll())).sort((a, b) => b.created - a.created); }
async function save(doc) { if (db) await req(store('readwrite').put(doc)); channel?.postMessage(1); }
async function remove(id) { if (db) await req(store('readwrite').delete(id)); docs = docs.filter((d) => d.id !== id); channel?.postMessage(1); }
if (channel) channel.onmessage = async () => { await loadDocs(); if (!document.activeElement?.closest('form')) render(); };

const urls = new Map();
const imageOf = (d) => {
  if (typeof d.image === 'string') return d.image;
  if (!urls.has(d.id)) urls.set(d.id, URL.createObjectURL(d.image));
  return urls.get(d.id);
};

/* ---------- Small helpers ---------- */
const when = (t) => new Date(t).toLocaleString([], { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
const pendingLines = () => [...docs].reverse().flatMap((d) => d.result.lines.filter((l) => lineState(d, l) === 'pending').map((l) => ({ d, l })));
const DOC_TAG = {
  review: ['warn', 'eye', 'Needs review'], waiting: ['info', 'clock', 'Waiting for prescriber'],
  ready: ['good', 'check', 'Complete'], unreadable: ['bad', 'alert', 'Nothing read'],
};
const LINE_TAG = {
  accepted: ['good', 'check', 'Accepted'], pending: ['warn', 'eye', 'Needs review'], confirmed: ['good', 'check', 'Confirmed'],
  left_out: ['', 'minus', 'Left out'], waiting: ['info', 'clock', 'Waiting for prescriber'],
};
const TAGS = { clean: 'Clean', printed: 'Printed', handwritten: 'Handwritten', smudged: 'Smudged', blank_field: 'Blank field',
  crossed_out: 'Crossed out', look_alike: 'Look-alike names', indic_note: 'Hindi or Telugu note', tilted: 'Tilted', low_quality: 'Low quality', stamp: 'Stamped' };
const LANG = { telugu: 'Telugu', hindi: 'Hindi', english: 'English', none: 'No note' };
const empty = (title, text, action = '') => `<div class="empty"><h2>${title}</h2><p>${text}</p>${action}</div>`;

let toastTimer;
function toast(text, undo) {
  const t = $('#toast');
  t.innerHTML = `<span>${esc(text)}</span>${undo ? '<button>Undo</button>' : ''}`;
  if (undo) t.querySelector('button').onclick = () => { t.classList.remove('show'); undo(); };
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), undo ? 8000 : 4000);
}
function ask({ title, text, input, ok, danger }) {
  const d = $('#ask');
  d.innerHTML = `<form method="dialog" class="sheet"><h2 id="ask-title">${esc(title)}</h2><p class="muted">${esc(text)}</p>
    ${input ? `<label class="field"><span>${esc(input)}</span><input type="text" name="v" required maxlength="60" autocomplete="name"></label>` : ''}
    <div class="row" style="justify-content:flex-end"><button class="btn" value="" formnovalidate>Cancel</button><button class="btn ${danger ? 'danger' : 'primary'}" value="ok">${esc(ok)}</button></div></form>`;
  d.returnValue = '';
  d.showModal();
  if (input) d.querySelector('input').focus();
  return new Promise((done) => d.addEventListener('close', () => done(d.returnValue === 'ok' ? (input ? d.querySelector('input').value.trim() : true) : null), { once: true }));
}
function download(name, text, type) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], { type }));
  a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
const exportCsv = (list, name) => download(name + '.csv', '\ufeff' + toCsv(list), 'text/csv');

/* ---------- Checking pages ---------- */
let jobs = [], running = false;
async function runJobs() {
  if (running) return;
  running = true;
  for (let j; (j = jobs.find((x) => x.state === 'waiting'));) {
    j.state = 'running'; jobsChanged();
    try {
      const blob = j.sample ? await sampleBlob(j.sample.id) : j.file;
      const result = await checkPage(blob, j.name);
      const same = docs.find((d) => d.result.document_sha256 === result.document_sha256);
      if (same) { j.state = 'done'; j.doc = same; j.note = 'Already in your workspace'; } else {
        const doc = { id: crypto.randomUUID?.() || String(Date.now() + Math.random()), name: j.name, created: Date.now(),
          image: j.sample ? j.sample.image : j.file, tags: j.sample?.tags || [], result, resolutions: {}, log: [] };
        docs.unshift(doc);
        j.state = 'done'; j.doc = doc;
        await save(doc).catch(() => { j.note = 'Checked, but this browser could not store it'; });
      }
    } catch (e) { j.state = 'failed'; j.note = e.message; }
    jobsChanged();
  }
  running = false;
}
function addJobs(list) {
  jobs = [...list.map((x) => ({ state: 'waiting', ...x })), ...jobs.filter((j) => j.state === 'waiting' || j.state === 'running')];
  runJobs();
}
function jobsChanged() {
  shell();
  const r = route();
  if (r.name === 'new') { const el = $('#jobs'); if (el) el.innerHTML = jobsHtml(); }
  else if (r.name === 'overview') render();
}
function addFiles(files) {
  const ok = [...files].filter((f) => ['image/jpeg', 'image/png', 'image/webp'].includes(f.type));
  if (ok.length < files.length) toast('Only JPEG, PNG and WebP images can be checked.');
  if (!ok.length) return;
  addJobs(ok.map((f) => ({ name: f.name || 'Pasted image', file: f })));
  location.hash = '#/new';
  jobsChanged();
}
function loadStarter() {
  const have = new Set(docs.map((d) => d.result.page_id));
  addJobs(samples.filter((s) => !have.has(s.id)).slice(0, 12).map((s) => ({ name: s.id, sample: s })));
}
const jobsHtml = () => {
  if (!jobs.length) return '';
  const done = jobs.filter((j) => j.state === 'done' || j.state === 'failed').length;
  return `<section class="panel"><header><h2>${done < jobs.length ? `Checking ${plural(jobs.length, 'page')}` : `${plural(jobs.length, 'page')} finished`}</h2>
    ${done === jobs.length && pendingLines().length ? '<a class="btn primary" href="#/queue">Start reviewing</a>' : ''}</header>
    <progress max="${jobs.length}" value="${done}" aria-label="Pages checked"></progress>
    <ul class="jobs">${jobs.map((j) => {
      const s = j.doc?.result.summary;
      const text = j.note || (s ? (s.lines ? `${plural(s.accept, 'line')} accepted, ${s.review} to review` : 'No medicine lines read') : j.state === 'running' ? 'Reading the page' : 'Waiting');
      return `<li>${j.state === 'running' ? '<span class="spin"></span>' : icon({ done: 'check', failed: 'alert', waiting: 'clock' }[j.state])}
        <div class="grow"><b>${esc(j.name)}</b><div class="muted small">${esc(text)}</div></div>${j.doc ? `<a class="btn" href="#/documents/${j.doc.id}">Open</a>` : ''}</li>`;
    }).join('')}</ul></section>`;
};

/* ---------- Decisions ---------- */
async function decide(doc, line, action, values) {
  let by = setting('mandu_reviewer');
  if (!by) {
    by = await ask({ title: 'Who is reviewing?', text: 'Your name goes beside each decision you make. You can change it in Settings.', input: 'Your name', ok: 'Continue' });
    if (!by) return;
    setting('mandu_reviewer', by);
  }
  const before = doc.resolutions[line.line], at = new Date().toISOString();
  const put = async (res, act) => {
    if (res) doc.resolutions[line.line] = res; else delete doc.resolutions[line.line];
    doc.log.unshift({ at: new Date().toISOString(), by, line: line.line, name: values?.name || line.as_read.name || '', action: act });
    let stored = true;
    await save(doc).catch(() => { stored = false; });
    shell(); render();
    return stored;
  };
  const next = route().name === 'queue' ? neighbour(1, true) : null;
  const stored = await put({ action, values, by, at }, action);
  if (next !== null) go('#/queue' + next);
  const said = { confirmed: 'Line confirmed', left_out: 'Line left out', waiting: 'Marked for the prescriber', reopened: 'Line sent back to review' }[action];
  toast(stored ? said : `${said}, but this browser could not store it`, () => put(before, 'undone'));
}
const go = (h) => { if (location.hash === h) render(); else location.hash = h; };

async function submitLine(form) {
  const doc = docs.find((d) => d.id === form.dataset.doc), line = doc.result.lines.find((l) => l.line === Number(form.dataset.line));
  const v = Object.fromEntries(new FormData(form));
  const { errors, warnings } = validate(v, rules.medicines);
  for (const f of form.querySelectorAll('.field')) {
    const msg = errors[f.dataset.f], input = f.querySelector('input, select');
    f.classList.toggle('bad', !!msg);
    f.querySelector('.err').textContent = msg || '';
    input.setAttribute('aria-invalid', !!msg);
  }
  const first = Object.keys(errors)[0];
  if (first) { form.elements[first].focus(); return; }
  const now = JSON.stringify(v), box = form.querySelector('.warnings');
  if (warnings.length && form.dataset.ack !== now) {
    form.dataset.ack = now;
    box.innerHTML = `<div class="notice" role="alert">${icon('alert')}<div>${warnings.map(esc).join('<br>')} Check the page again.</div></div>`;
    form.querySelector('[type=submit]').textContent = 'Confirm anyway';
    return;
  }
  const key = Object.keys(rules.medicines).find((k) => k.toLowerCase() === v.name.trim().toLowerCase());
  await decide(doc, line, 'confirmed', { ...v, name: key || v.name.trim(), strength: v.strength.trim(), frequency: v.frequency.trim().toUpperCase(), duration_days: Number(v.duration_days) });
}

/* ---------- Line pieces ---------- */
const FIELD_READS = { name: ['name'], strength: ['strength', 'unit'], frequency: ['frequency'], duration_days: ['duration'], timing: ['timing'] };
function hint(line, f) {
  if (!FIELD_READS[f]) return '';
  const one = FIELD_READS[f].map((k) => line.as_read[k]).filter((x) => x !== null && x !== undefined && x !== '').join(' ');
  const two = line.second_reading[FIELD_READS[f][0]];
  return `${one ? `Read as “${esc(one)}”` : 'Nothing was read'}${two ? `, then “${esc(two)}”` : ''}`;
}
function lineForm(d, l) {
  const v = prefill(l), doubt = flagged(l), crossed = isCrossedOut(l);
  for (const f in v) if (v[f] === '') doubt.add(f);
  const field = (f, w, control) => `<label class="field ${w} ${doubt.has(f) ? 'ask' : ''}" data-f="${f}"><span>${FIELD_LABEL[f]}</span>${control}
    ${doubt.has(f) ? `<span class="hint" style="font-weight:400">${hint(l, f)}</span>` : ''}<span class="err" role="alert"></span></label>`;
  const text = (f, extra = '') => `<input type="text" name="${f}" value="${esc(v[f])}" autocomplete="off" ${extra}>`;
  const opts = (list, cur) => ['<option value="">Choose</option>', ...list.map(([k, t]) => `<option value="${k}" ${k === cur ? 'selected' : ''}>${t}</option>`)].join('');
  const med = rules.medicines[v.name];
  return `<form data-doc="${d.id}" data-line="${l.line}" novalidate>
    ${crossed ? '<p class="small" style="margin-top:.75rem">Look at the page. If the line really is crossed out, leave it out. If it is only smudged, fill it in and confirm.</p>' : ''}
    <div class="form">
      ${field('name', 'w6', text('name', 'list="meds"'))}
      ${field('strength', 'w3', text('strength', 'inputmode="decimal" list="strengths"'))}
      ${field('unit', 'w3', `<select name="unit">${opts([...new Set(['mg', 'mcg', 'g', 'ml', 'IU', ...Object.values(rules.medicines).map((m) => m.unit)])].map((u) => [u, u]), v.unit)}</select>`)}
      ${field('frequency', 'w3', text('frequency', 'placeholder="1-0-1"'))}
      ${field('duration_days', 'w3', text('duration_days', 'inputmode="numeric"'))}
      ${field('timing', 'w6', `<select name="timing">${opts(Object.entries(FOOD), v.timing)}</select>`)}
    </div>
    <datalist id="meds">${Object.keys(rules.medicines).map((m) => `<option value="${esc(m)}">`).join('')}</datalist>
    <datalist id="strengths">${(med?.strengths || []).map((s) => `<option value="${esc(s)}">`).join('')}</datalist>
    <div class="warnings" style="margin-top:.875rem"></div>
    <div class="actions">
      <button type="submit" class="btn ${crossed ? '' : 'primary'}">${crossed ? 'Not crossed out, confirm' : 'Confirm line'}</button><button type="button" class="btn" data-act="leave">Leave out</button>
      <button type="button" class="btn" data-act="wait">Ask prescriber</button>
    </div></form>`;
}
const reads = (l) => `<details class="reads"><summary>Both readings</summary><div class="scroll-x"><table><thead><tr><th>Field</th><th>First reading</th><th>Second reading</th></tr></thead><tbody>
  ${Object.entries(FIELD_READS).map(([f, [k]]) => `<tr><td>${FIELD_LABEL[f]}</td><td>${esc([l.as_read[k], k === 'strength' ? l.as_read.unit : ''].filter(Boolean).join(' ')) || '<span class="muted">Nothing</span>'}</td>
  <td>${esc(l.second_reading[k]) || '<span class="muted">Not asked</span>'}</td></tr>`).join('')}</tbody></table></div></details>`;
const why = (l) => l.reasons.length ? `<ul class="why">${l.reasons.map((r) => `<li>${esc(r[0].toUpperCase() + r.slice(1))}</li>`).join('')}</ul>` : '';
function lineCard(d, l, open) {
  const st = lineState(d, l), v = finalValues(d, l), r = d.resolutions[l.line];
  const by = r && r.action !== 'reopened' ? `<p class="small muted" style="margin-top:.5rem">${st === 'waiting' ? 'Marked' : LINE_TAG[st][2]} by ${esc(r.by)}, ${when(r.at)}</p>` : '';
  const form = open && st === 'pending';
  return `<article class="line ${form ? 'open' : ''}" id="line-${l.line}" data-doc="${d.id}" data-line="${l.line}">
    <div class="head"><div class="grow"><div class="med">${medTitle(v)}</div><div class="sig">${medSig(v)}</div></div>${tag(...LINE_TAG[st])}</div>
    ${st === 'pending' || st === 'waiting' ? why(l) : ''}${by}${form ? lineForm(d, l) : ''}${reads(l)}
    ${form ? '' : `<div class="actions">${st === 'pending' ? `<a class="btn primary" href="#/documents/${d.id}/${l.line}">Review line</a>`
      : `<button class="btn" data-act="reopen">${st === 'waiting' ? 'Resolve now' : 'Send back to review'}</button>`}</div>`}</article>`;
}

/* ---------- Views ---------- */
const bar = (label, n, max) => `<li><span>${esc(label)}</span><span class="track" title="${esc(label)}: ${n}"><i style="width:${(100 * n) / max}%"></i></span><span class="v">${n}</span></li>`;
const docRows = (list) => `<div class="scroll-x"><table><thead><tr><th>Page</th><th>Status</th><th class="r">Lines</th><th class="r">To review</th><th>Added</th></tr></thead><tbody>
  ${list.map((d) => `<tr><td><a href="#/documents/${d.id}">${esc(d.name)}</a><div class="muted small">${esc(d.tags.map((t) => TAGS[t] || t).join(', ') || 'Uploaded')}</div></td>
  <td>${tag(...DOC_TAG[docState(d)])}</td><td class="r num">${d.result.lines.length}</td><td class="r num">${d.result.lines.filter((l) => lineState(d, l) === 'pending').length}</td>
  <td class="num muted" style="white-space:nowrap">${when(d.created)}</td></tr>`).join('')}</tbody></table></div>`;
const ACTION = { confirmed: ['check', 'confirmed'], left_out: ['minus', 'left out'], waiting: ['clock', 'marked for the prescriber'], reopened: ['undo', 'sent back'], undone: ['undo', 'undid the last decision on'] };
const feed = (items) => `<ul class="feed">${items.map(({ d, e }) => `<li>${icon(ACTION[e.action][0])}<div>${esc(e.by)} ${ACTION[e.action][1]} ${esc(e.name || 'a line')}${d ? ` on <a href="#/documents/${d.id}">${esc(d.name)}</a>` : ''}<time>${when(e.at)}</time></div></li>`).join('')}</ul>`;

const VIEWS = {
  overview() {
    if (!docs.length) {
      const busy = jobs.some((j) => j.state === 'running' || j.state === 'waiting');
      return `<div><h1>Overview</h1></div><section class="panel">${empty('No pages yet', 'Check your own page, or start with 12 synthetic prescriptions that carry smudges, stamps, crossed-out lines and food notes in Hindi or Telugu.',
        busy ? '<span class="spin"></span>' : '<div class="row"><button class="btn primary" data-act="starter">Load 12 sample pages</button><a class="btn" href="#/new">Check a page</a></div>')}</section>`;
    }
    const s = stats(docs), reasons = Object.entries(s.reasons).sort((a, b) => b[1] - a[1]);
    const log = docs.flatMap((d) => d.log.map((e) => ({ d, e }))).sort((a, b) => (a.e.at < b.e.at ? 1 : -1)).slice(0, 6);
    return `<div><h1>Overview</h1></div>
      <section class="lead"><div><h2>${s.pending ? `${plural(s.pending, 'line')} need${s.pending === 1 ? 's' : ''} a pharmacist` : 'Nothing is waiting for review'}</h2>
        <p>${s.pending ? 'Each one comes with the reason it was stopped and the page beside it.' : s.waiting ? `${plural(s.waiting, 'line')} still waiting for a prescriber.` : 'Every line has been accepted or decided by a person.'}</p></div>
        ${s.pending ? '<a class="btn big" href="#/queue">Start reviewing</a>' : '<a class="btn big" href="#/new">Check a page</a>'}</section>
      <dl class="figures">
        <div><dt>Pages checked</dt><dd class="num">${s.docs}</dd><dd>${plural(s.lines, 'medicine line')}</dd></div>
        <div><dt>Accepted automatically</dt><dd class="num">${s.lines ? pct(s.accepted / s.lines, 0) : '–'}</dd><dd>${s.accepted} of ${plural(s.lines, 'line')}</dd></div>
        <div><dt>Decided by a person</dt><dd class="num">${s.resolved}</dd><dd>${s.waiting ? `${s.waiting} waiting for a prescriber` : 'Confirmed or left out'}</dd></div>
        <div><dt>Model mistakes stopped</dt><dd class="num">${s.known ? `${s.modelWrong - s.slipped}/${s.modelWrong}` : '–'}</dd><dd>${s.known ? 'On sample pages, where answers are known' : 'Only known for sample pages'}</dd></div>
      </dl>
      <div class="cols"><section class="panel c7"><header><h2>Why lines were stopped</h2><span class="muted small">Lines per reason</span></header>
        ${reasons.length ? `<ul class="bars">${reasons.map(([k, n]) => bar(k, n, reasons[0][1])).join('')}</ul>` : '<p class="muted">No line has been stopped yet.</p>'}</section>
      <section class="panel c5"><header><h2>Recent decisions</h2></header>${log.length ? feed(log) : '<p class="muted">Decisions you make in the review queue show up here.</p>'}</section>
      <section class="panel c12"><header><h2>Recent pages</h2><a class="btn plain" href="#/documents">All pages</a></header>${docRows(docs.slice(0, 6))}</section></div>`;
  },

  queue(id, n) {
    const items = pendingLines();
    if (!items.length) return `<div><h1>Review queue</h1></div><section class="panel">${empty('The queue is empty', docs.length ? 'Every line has been accepted or decided.' : 'Lines that can’t be proven right will wait here for you.', '<a class="btn primary" href="#/new">Check a page</a>')}</section>`;
    const cur = items.find((x) => x.d.id === id && x.l.line === Number(n)) || items[0];
    return `<div class="spread"><div><h1>Review queue</h1><p>${plural(items.length, 'line')} waiting. Fields in doubt start empty: fill them in from the page.</p></div>
      <div class="row"><button class="btn" data-act="step" data-by="-1">Previous <kbd>K</kbd></button><button class="btn" data-act="step" data-by="1">Next <kbd>J</kbd></button></div></div>
      <div class="queue"><div class="qlist" role="group" aria-label="Lines waiting">${items.map((x) => `<button data-act="pick" data-to="/${x.d.id}/${x.l.line}" aria-current="${x === cur}">
        <b>${esc(x.l.as_read.name || 'Name not read')}</b><span>${esc(x.d.name)}, line ${x.l.line}</span></button>`).join('')}</div>
      <div class="viewer" data-viewer="${cur.d.id}"></div>
      <article class="line" data-doc="${cur.d.id}" data-line="${cur.l.line}"><div class="muted small"><a href="#/documents/${cur.d.id}">${esc(cur.d.name)}</a>, line ${cur.l.line}</div>
        <div class="med" style="margin-top:.2rem">${esc(cur.l.as_read.name || 'Name not read')}</div>${why(cur.l)}${lineForm(cur.d, cur.l)}${reads(cur.l)}</article></div>`;
  },

  documents(id, n) {
    if (id) return documentView(id, n);
    if (!docs.length) return `<div><h1>Pages</h1></div><section class="panel">${empty('No pages yet', 'Pages you check are listed here with their status.', '<a class="btn primary" href="#/new">Check a page</a>')}</section>`;
    const q = ui.q.toLowerCase();
    const list = docs.filter((d) => (ui.status === 'all' || docState(d) === ui.status)
      && (!q || [d.name, ...d.tags.map((t) => TAGS[t] || t), ...d.result.lines.map((l) => finalValues(d, l).name)].join(' ').toLowerCase().includes(q)));
    return `<div class="spread"><div><h1>Pages</h1><p>Stored in this browser only.</p></div><button class="btn" data-act="csv">${icon('down')}Export CSV</button></div>
      <section class="panel"><header><div class="seg" role="group" aria-label="Status">${[['all', 'All'], ['review', 'Needs review'], ['waiting', 'Waiting'], ['ready', 'Complete']].map(([k, t]) => `<button data-act="status" data-k="${k}" aria-pressed="${ui.status === k}">${t}</button>`).join('')}</div>
      <label style="flex:0 1 18rem"><span class="sr">Search pages</span><input type="search" id="q" value="${esc(ui.q)}" placeholder="Page or medicine"></label></header>
      ${list.length ? docRows(list) : empty('No match', 'Try another name or status.')}</section>`;
  },

  new() {
    const cached = health?.backend === 'cached', tags = Object.keys(TAGS).filter((t) => samples.some((s) => s.tags.includes(t)));
    const list = samples.filter((s) => !ui.tag || s.tags.includes(ui.tag)), shown = ui.all ? list : list.slice(0, 18);
    return `<div><h1>Check pages</h1><p>JPEG, PNG or WebP, up to 10 MB each. Use only synthetic or permitted documents.</p></div>
      ${cached ? `<div class="notice info">${icon('info')}<div>This service is running on saved readings, so it knows only the sample pages below. Connect a model to read your own pages. <a href="#/api">How to connect one</a></div></div>` : ''}
      <div class="drop" id="drop">${icon('up')}<h2>Drop pages here</h2><p class="muted">You can also paste an image.</p>
        <div class="row"><label class="btn primary">Choose files<input class="sr" type="file" id="files" accept="image/jpeg,image/png,image/webp" multiple></label>
        <label class="btn">${icon('camera')}Take a photo<input class="sr" type="file" id="photo" accept="image/*" capture="environment"></label></div></div>
      <div id="jobs">${jobsHtml()}</div>
      <section class="panel"><header><h2>Sample pages</h2><button class="btn primary" data-act="runsamples" ${ui.picked.size ? '' : 'disabled'}>${ui.picked.size ? `Check ${plural(ui.picked.size, 'page')}` : 'Select pages'}</button></header>
        <div class="seg" role="group" aria-label="Kind of page" style="margin-bottom:1rem"><button data-act="tag" data-k="" aria-pressed="${!ui.tag}">All</button>${tags.map((t) => `<button data-act="tag" data-k="${t}" aria-pressed="${ui.tag === t}">${TAGS[t]}</button>`).join('')}</div>
        <div class="picker">${shown.map((s) => `<button data-act="sample" data-id="${s.id}" aria-pressed="${ui.picked.has(s.id)}"><div class="thumb"><img loading="lazy" src="${s.image}" alt=""></div><span class="tick">${icon('check')}</span>
          <b>${s.id}</b><small>${plural(s.lines, 'line')}. ${s.tags.map((t) => TAGS[t] || t).join(', ')}</small></button>`).join('')}</div>
        ${shown.length < list.length ? `<div class="actions"><button class="btn" data-act="allsamples">Show all ${list.length}</button></div>` : ''}</section>`;
  },

  summary() {
    const cached = health?.backend === 'cached', list = docs.filter((d) => ui.forSummary.has(d.id)), n = list.length + ui.labs.size, fresh = ui.brief?.body === summaryBody();
    return `<div><h1>Doctor summary</h1><p>Choose the earlier prescriptions and lab reports of one patient. The doctor gets one clear list: what is proven, what differs, and what nobody could read for certain.</p></div>
      ${n > 1 && (list.some((d) => d.tags.length) || hasLabSample()) ? `<div class="notice info">${icon('info')}<div>Sample pages belong to different made-up patients. They are put together here only to show how this works.</div></div>` : ''}
      <div class="cols"><section class="panel c5"><header><h2>Earlier pages</h2><button class="btn primary" data-act="summarise" ${n ? '' : 'disabled'}>${n ? `Summarise ${plural(n, 'page')}` : 'Choose pages'}</button></header>
        <label class="field" style="margin-bottom:.75rem"><span>Patient’s age in years</span><input type="number" id="age" min="0" max="120" step="1" value="${esc(ui.age)}"><span class="hint" style="font-weight:400">Under 18, no line is accepted without a person.</span></label>
        ${docs.length ? `<ul class="feed">${docs.map((d) => `<li><button class="row grow" style="flex-wrap:nowrap" data-act="sumpick" data-id="${d.id}" aria-pressed="${ui.forSummary.has(d.id)}">${icon(ui.forSummary.has(d.id) ? 'check' : 'plus')}<span class="grow">${esc(d.name)}<span class="muted small"> ${plural(d.result.lines.length, 'line')}</span></span>${tag(...DOC_TAG[docState(d)])}</button></li>`).join('')}</ul>`
          : empty('No pages yet', 'Check the patient’s earlier prescriptions first.', '<a class="btn" href="#/new">Check pages</a>')}
        <h2 style="margin-top:1.25rem">Lab reports</h2><ul class="feed">${[...new Set([...labSamples.map((s) => s.id), ...ui.labs.keys()])].map((id) => `<li><button class="row grow" style="flex-wrap:nowrap" data-act="labpick" data-id="${esc(id)}" aria-pressed="${ui.labs.has(id)}">${icon(ui.labs.has(id) ? 'check' : 'plus')}<span class="grow">${esc(id)}<span class="muted small"> ${ui.labs.has(id) ? `${ui.labs.get(id).summary.accept} of ${plural(ui.labs.get(id).lines.length, 'row')} proven` : 'sample'}</span></span></button>${labSamples.some((s) => s.id === id) ? `<a class="small" href="/v1/samples/${esc(id)}/image" target="_blank" rel="noopener">See page</a>` : ''}</li>`).join('')}</ul>
        ${cached ? '' : '<label class="field"><span>Add a lab report image</span><input type="file" id="labfile" accept="image/jpeg,image/png,image/webp"></label>'}</section>
      <div class="c7 stack">${fresh ? briefHtml(ui.brief.res) : '<section class="panel"><p class="muted">The summary appears here.</p></section>'}</div></div>${fresh ? briefSheet(ui.brief.res) : ''}`;
  },

  read() {
    const cached = health?.backend === 'cached';
    const presets = ['List every item with its price as a table', 'Copy the handwritten notes only', 'Return names, dates and reference numbers as JSON'];
    return `<div><h1>Read a document</h1><p>Turns any page into text: notes, forms or bills. Nothing here is checked, so don’t use it for medicines.</p></div>
      ${cached ? `<div class="notice info">${icon('info')}<div>Reading other documents needs a model. This service is running on saved readings of the sample prescriptions. <a href="#/api">How to connect one</a></div></div>` : ''}
      <div class="cols"><form class="panel stack c5" id="readform"><label class="field"><span>Page image</span><input type="file" name="file" accept="image/jpeg,image/png,image/webp" required ${cached ? 'disabled' : ''}></label>
        <label class="field"><span>What to extract</span><textarea name="prompt" maxlength="2000" placeholder="Leave empty for the whole page" ${cached ? 'disabled' : ''}></textarea></label>
        <div class="row">${presets.map((p) => `<button type="button" class="btn small" style="white-space:normal;border-radius:12px" data-act="preset" ${cached ? 'disabled' : ''}>${p}</button>`).join('')}</div>
        <button class="btn primary" ${cached ? 'disabled' : ''}>Read page</button></form>
      <section class="panel c7"><header><h2>Text</h2>${ui.text ? '<button class="btn" data-act="copytext">Copy</button>' : ''}</header>${ui.text ? `<pre style="white-space:pre-wrap" tabindex="0">${esc(ui.text)}</pre>` : '<p class="muted">The text appears here.</p>'}</section></div>`;
  },

  medicines() {
    const t = rules.thresholds, q = ui.mq.toLowerCase(), list = Object.entries(rules.medicines).filter(([k]) => k.toLowerCase().includes(q));
    return `<div><h1>Medicines and checks</h1><p>What every line is compared with before it can be accepted.</p></div><div class="cols">
      <section class="panel c7"><header><h2>${plural(Object.keys(rules.medicines).length, 'known medicine')}</h2><label style="flex:0 1 16rem"><span class="sr">Search medicines</span><input type="search" id="mq" value="${esc(ui.mq)}" placeholder="Medicine name"></label></header>
        ${list.length ? `<div class="scroll-x"><table><thead><tr><th>Medicine</th><th>Form</th><th>Usual strengths</th></tr></thead><tbody>${list.map(([k, m]) => `<tr><td><b>${esc(k)}</b></td><td class="muted">${esc(m.forms.map((f) => ({ Tab: 'Tablet', Cap: 'Capsule' }[f] || f)).join(', '))}</td><td class="num">${esc(m.strengths.join(', '))} ${esc(m.unit)}</td></tr>`).join('')}</tbody></table></div>` : empty('No match', 'A medicine outside this list always goes to a pharmacist.')}</section>
      <section class="panel stack c5"><h2>A line is accepted only if</h2><ul class="feed">${[
        `the name is at least a ${pct(t.name_min_ratio, 0)} match to one medicine`,
        `no other medicine comes within ${pct(t.name_min_margin, 0)} of that match, unless the name is exact`,
        'the strength is a usual one for that medicine', 'the dose pattern, duration and food note can all be understood',
        'a second reading gives the same strength, dose and duration', `the second reading is at least ${pct(t.pass2_min_prob, 0)} confident`,
        'neither reading says the line is crossed out'].map((x) => `<li>${icon('check')}<div>${x}</div></li>`).join('')}</ul>
        <p class="muted small">The three limits were chosen on calibration pages and then frozen. The medicine list covers tablets and capsules only, and is not medical advice.</p></section></div>`;
  },

  results() {
    if (!results?.available) return `<div><h1>Results</h1></div><section class="panel">${empty('No scored run yet', 'Real results appear here once a Patram run has been scored. Simulated numbers are never shown.')}</section>`;
    const L = results.levels, I = results.intervals_95, N = { raw: 'Patram alone', rules: 'With rules', full: 'Mandu Check' }, K = ['raw', 'rules', 'full'];
    const max = Math.max(...K.map((k) => L[k].accepted)), a = results.abstention || {}, full = L.full;
    const span = (k, m) => { const [lo, hi] = I[k][m]; return `${pct(L[k][m])} <span class="muted">(${pct(lo)} to ${pct(hi)})</span>`; };
    const acc = Object.entries(results.field_accuracy || {});
    const langs = ['telugu', 'hindi', 'english', 'none'].filter((k) => results.by_note_language?.[k]).map((k) => [LANG[k], results.by_note_language[k]]);
    const noise = Object.entries(results.by_page_type || {}).filter(([k]) => k !== 'clean' && k !== 'printed').sort((x, y) => y[1].raw.silent_errors - x[1].raw.silent_errors);
    const worst = Math.max(1, ...noise.map(([, x]) => x.raw.silent_errors)), tel = results.by_note_language?.telugu;
    return `<div><h1>Results</h1><p>Real Patram 1.5 readings of the held-out synthetic test pages. Limits were frozen first, and the pages were scored once.</p></div>
      ${full.silent_errors ? '' : `<div class="notice">${icon('info')}<div>No errors in ${full.accepted} accepted lines is not proof of a zero error rate. The true rate could still be up to about ${pct(1 - 0.05 ** (1 / full.accepted))}, and these pages are cleaner than real ones.</div></div>`}
      <div class="cols"><section class="panel c7"><header><h2>Accepted lines, right and wrong</h2><div class="legend"><span><i style="background:var(--good-mark)"></i>Right</span><span><i style="background:var(--bad-mark)"></i>Silent error</span></div></header>
        <ul class="bars">${K.map((k) => { const e = L[k].silent_errors, ok = L[k].accepted - e; return `<li><span>${N[k]}</span><span class="track" title="${N[k]}: ${ok} right, ${e} silent errors"><i class="ok" style="width:${(100 * ok) / max}%"></i>${e ? `<i class="err" style="width:${(100 * e) / max}%"></i>` : ''}</span><span class="v" title="Silent errors">${e} wrong</span></li>`; }).join('')}</ul></section>
      <section class="panel c5"><header><h2>Coverage</h2><span class="muted small">With 95% interval</span></header><ul class="bars">${K.map((k) => { const [lo, hi] = I[k].coverage; return `<li><span>${N[k]}</span><span class="ci" title="${N[k]}: ${pct(lo)} to ${pct(hi)}"><b style="left:${lo * 100}%;width:${(hi - lo) * 100}%"></b><i style="left:${L[k].coverage * 100}%"></i></span><span class="v">${pct(L[k].coverage)}</span></li>`; }).join('')}</ul>
        <p class="muted small" style="margin-top:.75rem">Share of readable lines accepted correctly, on a scale from 0 to 100%.</p></section>
      ${langs.length ? `<section class="panel c12"><header><h2>By language of the food note</h2></header><div class="scroll-x"><table><thead><tr><th>Note on the page</th><th class="r">Lines</th><th>Patram alone</th><th>Mandu Check</th><th class="r">Sent to a pharmacist</th></tr></thead><tbody>
        ${langs.map(([t, x]) => `<tr><td><b>${t}</b></td><td class="r num">${x.lines}</td>${['raw', 'full'].map((k) => `<td>${x[k].silent_errors ? tag('bad', 'x', `${x[k].silent_errors} wrong of ${x[k].accepted} accepted`) : tag(x[k].accepted ? 'good' : 'warn', x[k].accepted ? 'check' : 'eye', x[k].accepted ? `0 wrong of ${x[k].accepted} accepted` : 'None accepted')}</td>`).join('')}<td class="r num">${x.full.sent_to_review}</td></tr>`).join('')}</tbody></table></div>
        ${tel && !tel.full.accepted ? '<p class="muted small" style="margin-top:.75rem">Patram garbles most Telugu notes, so every one of these lines goes to a person. That is safe, but Telugu is not automated yet.</p>' : ''}</section>` : ''}
      ${noise.length ? `<section class="panel c12"><header><h2>On noisy and difficult pages</h2><span class="muted small">Silent errors from Patram alone. One page can be in several rows.</span></header>
        <div class="scroll-x"><table><thead><tr><th>Kind of page</th><th class="r">Pages</th><th style="width:38%">Patram alone</th><th class="r">Errors</th><th class="r">Mandu Check errors</th><th class="r">Coverage</th></tr></thead><tbody>${noise.map(([k, x]) => `<tr><td>${TAGS[k] || esc(k)}</td><td class="r num">${x.pages}</td><td><span class="track" title="${TAGS[k] || esc(k)}: ${x.raw.silent_errors} silent errors">${x.raw.silent_errors ? `<i class="err" style="width:${(100 * x.raw.silent_errors) / worst}%"></i>` : ''}</span></td><td class="r num"><b>${x.raw.silent_errors}</b></td><td class="r num"><b>${x.full.silent_errors}</b></td><td class="r num">${x.full.coverage === null ? '–' : pct(x.full.coverage)}</td></tr>`).join('')}</tbody></table></div></section>` : ''}
      <section class="panel c12"><header><h2>All figures</h2></header><div class="scroll-x"><table><thead><tr><th>Level</th><th class="r">Accepted</th><th class="r">Silent errors</th><th>Silent error rate</th><th>Coverage</th><th class="r">To review</th><th class="r">Medicines lost</th></tr></thead><tbody>
        ${K.map((k) => `<tr><td><b>${N[k]}</b></td><td class="r num">${L[k].accepted}</td><td class="r num">${L[k].silent_errors}</td><td class="num">${span(k, 'silent_error_rate')}</td><td class="num">${span(k, 'coverage')}</td><td class="r num">${L[k].sent_to_review}</td><td class="r num">${L[k].wrongly_dropped}</td></tr>`).join('')}</tbody></table></div>
        <p class="muted small" style="margin-top:.75rem">Brackets give 95% intervals from resampling whole pages. Medicines lost are real medicines the model called crossed out. Reproduce with <code>python eval.py</code>.</p></section>
      ${acc.length ? `<section class="panel c7"><header><h2>What Patram read correctly</h2><span class="muted small">Per field, before any checks</span></header><ul class="bars">${acc.map(([f, x]) => `<li><span>${FIELD_LABEL[f]}</span><span class="track"><i style="width:${x * 100}%"></i></span><span class="v">${pct(x)}</span></li>`).join('')}</ul></section>` : ''}
      ${a.smudged_total ? `<section class="panel c5"><header><h2>When Patram should hold back</h2></header><table><tbody>${[['Smudged strengths left unread', a.smudged_abstained, a.smudged_total], ['Blank durations returned empty', a.blank_null, a.blank_total], ['Crossed-out lines flagged', a.struck_flagged, a.struck_total]].map(([t, x, y]) => `<tr><td>${t}</td><td class="r num"><b>${x} of ${y}</b></td></tr>`).join('')}</tbody></table></section>` : ''}</div>`;
  },

  api() {
    const u = location.origin, code = {
      curl: `curl -X POST "${u}/v1/check?profile=prescription" \\\n  -H "X-API-Key: YOUR_KEY" \\\n  -F "file=@prescription.jpg"`,
      Python: `# clients/python_client.py, standard library only\nfrom clients.python_client import check\n\nresult = check("prescription.jpg", "${u}", key="YOUR_KEY")\nfor line in result["lines"]:\n    print(line["decision"], line["medicine"]["name"], line["reasons"])`,
      JavaScript: `const body = new FormData();\nbody.append("file", file);\n\nconst res = await fetch("${u}/v1/check", {\n  method: "POST",\n  headers: { "X-API-Key": "YOUR_KEY" },\n  body,\n});\nconst { lines } = await res.json();`,
    };
    const last = docs.find((d) => d.result.lines.length);
    return `<div class="spread"><div><h1>API</h1><p>Every check in this console is one HTTP call you can make yourself.</p></div><a class="btn" href="/docs">Interactive reference</a></div>
      <div class="cols"><section class="panel c7"><header><h2>Check a page</h2><div class="seg" role="group" aria-label="Language">${Object.keys(code).map((k) => `<button data-act="lang" data-k="${k}" aria-pressed="${ui.lang === k}">${k}</button>`).join('')}</div></header>
        <pre tabindex="0" id="code">${esc(code[ui.lang])}</pre><div class="actions"><button class="btn" data-act="copycode">Copy</button></div></section>
      <section class="panel c5"><header><h2>This service</h2></header><table><tbody>${[['Status', health ? 'Running' : 'Not reachable'], ['Version', health?.version], ['Model source', health?.backend === 'cached' ? 'Saved readings of the sample pages' : health?.backend], ['Model', health?.model], ['API key', health ? (health.auth === 'api_key' ? 'Required' : 'Not required') : null]].filter((x) => x[1]).map(([k, v]) => `<tr><td class="muted">${k}</td><td class="r">${esc(v)}</td></tr>`).join('')}</tbody></table></section>
      <section class="panel c12"><header><h2>Endpoints</h2></header><div class="scroll-x"><table><tbody>${[['POST /v1/check', 'Read and check a page. Each line comes back as accept or review, with reasons and both readings.'], ['POST /v1/read', 'Read any document as text, or extract what your prompt asks for. No checks.'], ['GET /v1/rules', 'The known medicines and the limits a line is checked against.'], ['GET /v1/profiles', 'Document types that have checks.'], ['GET /v1/results', 'Scores of the real Patram run.'], ['GET /v1/samples', 'Synthetic pages for trying the service.'], ['GET /v1/health', 'Status, model source and whether a key is needed.']].map(([k, v]) => `<tr><td style="white-space:nowrap"><code>${k}</code></td><td>${v}</td></tr>`).join('')}</tbody></table></div></section>
      <section class="panel c5"><h2>Connect a model</h2><p class="muted" style="margin:.5rem 0 .875rem">Set these before starting the service. Any OpenAI-compatible vision endpoint works.</p><pre tabindex="0">MANDU_BACKEND=openai\nMANDU_OPENAI_BASE_URL=http://localhost:8001/v1\nMANDU_OPENAI_MODEL=bharatgenai/Patram1.5-7B</pre></section>
      <section class="panel c7"><h2 style="margin-bottom:.875rem">${last ? `Response for ${esc(last.name)}` : 'Example response'}</h2>${last ? `<pre tabindex="0">${esc(JSON.stringify(last.result, null, 2))}</pre>` : '<p class="muted">Check a page to see its full response here.</p>'}</section></div>`;
  },

  settings() {
    const theme = setting('mandu_theme');
    return `<div><h1>Settings</h1></div><div class="cols"><section class="panel stack c7"><h2>Reviewing</h2>
        <label class="field"><span>Your name</span><input type="text" data-set="mandu_reviewer" value="${esc(setting('mandu_reviewer'))}" maxlength="60" autocomplete="name"><span class="hint" style="font-weight:400">Shown beside each decision you make.</span></label>
        <label class="field"><span>API key</span><input type="password" data-set="mandu_key" value="${esc(setting('mandu_key'))}" autocomplete="off"><span class="hint" style="font-weight:400">${health?.auth === 'api_key' ? 'This service needs one.' : 'This service doesn’t need one.'} It is stored in this browser and sent only to this service.</span></label></section>
      <section class="panel stack c5"><h2>Appearance</h2><div class="seg" role="group" aria-label="Appearance" style="justify-self:start">${[['', 'System'], ['light', 'Light'], ['dark', 'Dark']].map(([k, t]) => `<button data-act="theme" data-k="${k}" aria-pressed="${theme === k}">${t}</button>`).join('')}</div>
        <h2>Shortcuts</h2><table><tbody>${[['Search and commands', 'Ctrl K'], ['Check pages', 'N'], ['Next line in the queue', 'J'], ['Previous line in the queue', 'K']].map(([t, k]) => `<tr><td>${t}</td><td class="r"><kbd>${k}</kbd></td></tr>`).join('')}</tbody></table></section>
      <section class="panel stack c12"><h2>Workspace data</h2><p class="muted">Pages, readings and decisions are stored in this browser only. Clearing the browser’s data removes them.</p>
        <div class="row"><button class="btn" data-act="csv" ${docs.length ? '' : 'disabled'}>Export CSV</button><button class="btn" data-act="json" ${docs.length ? '' : 'disabled'}>Export JSON</button><button class="btn danger" data-act="wipe" ${docs.length ? '' : 'disabled'}>Delete all pages</button></div></section></div>`;
  },
};

const summaryBody = () => JSON.stringify({ age: ui.age === '' ? null : Number(ui.age), labs: [...ui.labs].map(([name, r]) => ({ name, lines: r.lines })), pages: summaryPages(docs.filter((d) => ui.forSummary.has(d.id))) });
const hasLabSample = () => labSamples.some((s) => ui.labs.has(s.id));
const RANGE = { above: ['warn', 'up', 'Above printed range'], below: ['warn', 'down', 'Below printed range'], within: ['good', 'check', 'Within printed range'] };
async function addLab(name, blob) {
  try { ui.labs.set(name, await checkPage(blob, name, 'lab_report')); } catch (e) { toast(e.message); }
  if (route().name === 'summary') render();
}
const labGap = (r) => `${plural(r.lab_open, 'other result')} could not be proven and may be high or low. See the last list.`;
function briefHtml(r) {
  const n = r.open.length + r.unread_pages.length;
  return `<div class="row"><button class="btn primary" data-act="print">${icon('print')}Save as PDF or print</button></div><div class="notice ${n ? '' : 'info'}">${icon(n ? 'alert' : 'check')}<div>${n ? `Not complete: ${plural(n, 'item')} below could not be proven. Ask the patient or see the page.` : 'Every line on these pages was proven or confirmed.'}</div></div>
    ${r.care_note ? `<div class="notice ${r.care === 'child' ? 'bad' : ''}">${icon('info')}<div>${esc(r.care_note)}</div></div>` : ''}
    ${r.ai.used ? `<section class="panel"><header><h2>In short</h2><span class="muted small">Grouped by ${esc(r.ai.model)}. Doses filled in from checked lines.</span></header>${r.ai.sentences.map((s) => `<p>${esc(s)}</p>`).join('')}</section>` : ''}
    ${r.lab_results.length ? `<section class="panel"><header><h2>${plural(r.lab_results.length, 'proven lab result')}</h2></header>${r.lab_open ? `<p>${labGap(r)}</p>` : ''}<ul class="feed">${r.lab_results.map((t) => `<li><div class="grow"><b>${esc(t.test)}</b> ${esc(t.result)} ${esc(t.unit)}<div class="muted small">Printed range ${esc(t.range)} (${esc(t.page)}, row ${t.line})</div></div>${tag(...RANGE[t.status])}</li>`).join('')}</ul></section>` : ''}
    <section class="panel"><header><h2>${plural(r.medicines.length, 'proven medicine')}</h2></header>${r.medicines.length ? `<div class="lines">${r.medicines.map((m) => `<div><div class="row"><b>${esc(m.name)}</b>${m.differs ? tag('warn', 'alert', 'Differs between pages') : m.entries.length > 1 ? tag('info', 'docs', `Same on ${plural(m.entries.length, 'line')}`) : ''}</div>
      ${m.entries.map((e) => `<div class="small">${esc(e.text)} <span class="muted">(${esc(e.page)}, line ${e.line}, ${e.by === 'checks' ? 'passed every check' : 'confirmed by a person'})</span></div>`).join('')}</div>`).join('')}</div>` : '<p class="muted">Nothing on these pages is proven yet.</p>'}</section>
    ${n ? `<section class="panel"><header><h2>Ask or check</h2></header><ul class="feed">${r.open.map((o) => `<li>${icon('eye')}<div>${esc(o.page)}, line ${o.line}: ${o.looks_like ? `looks like ${esc(o.looks_like)}, not confirmed` : 'not read'}<div class="muted small">${esc(o.reasons.join('; ') || 'Not complete')}</div></div></li>`).join('')}${r.unread_pages.map((p) => `<li>${icon('alert')}<div>${esc(p)}: nothing could be read</div></li>`).join('')}</ul></section>` : ''}
    <p class="muted small">${r.ai.used ? '' : `No AI wording: ${esc(r.ai.why_not)}. The facts above do not need it. `}${esc(r.disclaimer)}</p>`;
}

/** The same summary as one plain sheet: the browser's print dialog saves it as a PDF, in any script. */
function briefSheet(r) {
  let part = 0;
  const n = r.open.length + r.unread_pages.length, labs = r.lab_results, sample = hasLabSample() || docs.some((d) => ui.forSummary.has(d.id) && d.tags.length);
  const row = (m, e) => `<tr><td><b>${esc(m.name)}</b>${m.differs ? '<br>Pages differ: check' : ''}</td><td>${esc(e.strength)} ${esc(e.unit)}</td><td>${esc(dose(e.frequency)?.text || e.frequency)}</td><td>${esc(plural(e.duration_days, 'day'))}</td><td>${esc(FOOD[e.food_timing])}</td><td>${esc(e.page)}, line ${e.line}</td></tr>`;
  return `<section class="print"><h1>Earlier medicines${ui.labs.size ? ' and lab results' : ''}, for the doctor</h1>
    <p>Age: <b>${r.age === null ? 'not given' : r.age}</b>. Pages read: <b>${r.pages}</b>. Prepared ${when(Date.now())}. ${n ? `<b>NOT COMPLETE: ${plural(n, 'item')} still to check.</b>` : 'Every line was proven or confirmed.'}</p>
    ${r.care_note ? `<p><b>${esc(r.care_note)}</b></p>` : ''}${r.ai.sentences.map((s) => `<p>${esc(s)}</p>`).join('')}
    <h2>${++part}. Medicines read with certainty</h2>${r.medicines.length ? `<table><thead><tr><th>Medicine</th><th>Strength</th><th>When</th><th>How long</th><th>Food</th><th>From</th></tr></thead><tbody>${r.medicines.flatMap((m) => m.entries.map((e) => row(m, e))).join('')}</tbody></table>` : '<p>None.</p>'}
    ${labs.length ? `<h2>${++part}. Lab results read with certainty</h2>${r.lab_open ? `<p><b>${labGap(r)}</b></p>` : ''}<table><thead><tr><th>Test</th><th>Result</th><th>Printed range</th><th>Against that range</th><th>From</th></tr></thead><tbody>${labs.map((t) => `<tr><td><b>${esc(t.test)}</b></td><td>${esc(t.result)} ${esc(t.unit)}</td><td>${esc(t.range)}</td><td>${t.status === 'within' ? 'Within' : `<b>${t.status === 'above' ? 'ABOVE' : 'BELOW'}</b>`}</td><td>${esc(t.page)}, row ${t.line}</td></tr>`).join('')}</tbody></table>` : ''}
    ${n ? `<h2>${++part}. Ask the patient or see the page</h2><table><thead><tr><th>Page</th><th>Looks like (not confirmed)</th><th>Why</th></tr></thead><tbody>${r.open.map((o) => `<tr><td>${esc(o.page)}, line ${o.line}</td><td>${esc(o.looks_like || 'Not read')}</td><td>${esc(o.reasons.join('; ') || 'Not complete')}</td></tr>`).join('')}${r.unread_pages.map((p) => `<tr><td>${esc(p)}</td><td>Not read</td><td>Nothing could be read</td></tr>`).join('')}</tbody></table>` : ''}
    <p>${esc(r.disclaimer)} These are earlier records, not proof of what the patient takes today.${labs.length ? ' Above or below is worked out only from the range printed on the report.' : ''} Not a medical device. ${sample ? 'SYNTHETIC SAMPLE.' : ''}</p></section>`;
}

/** The page explained for one kind of reader (roles.js decides what each may see). */
function explainHtml(d) {
  const saved = ui.role || setting('mandu_role'), role = ROLES[saved] ? saved : 'patient', x = explain(role, d, rules.medicines);
  const facts = (rows) => rows.length ? `<dl class="facts">${rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>` : '';
  return `<div class="row"><span class="small muted">I am a</span><div class="seg" role="group" aria-label="Explain for">${Object.entries(ROLES).map(([k, t]) => `<button data-act="role" data-k="${k}" aria-pressed="${role === k}">${t}</button>`).join('')}</div></div>
    <p class="muted">${esc(x.intro)}</p>${x.alert ? `<div class="notice">${icon('alert')}<div>${esc(x.alert)}</div></div>` : ''}
    ${x.facts.length ? `<section class="panel"><h2>This page</h2>${facts(x.facts)}</section>` : ''}
    <div class="lines">${x.cards.map((c) => `<article class="line"><div class="head"><div class="grow med">${esc(c.title)}</div>${tag(...c.status)}</div>${facts(c.rows)}${c.note ? `<p class="small" style="margin-top:.5rem">${esc(c.note)}</p>` : ''}</article>`).join('')}</div>`;
}

function documentView(id, n) {
  const d = docs.find((x) => x.id === id);
  if (!d) return `<div><h1>Page not found</h1><p>It may have been deleted, or it is stored in another browser.</p></div><div><a class="btn" href="#/documents">All pages</a></div>`;
  const lines = d.result.lines, known = lines.some((l) => l.truth), wrong = lines.filter(modelWrong), st = docState(d);
  const tab = ui.tab === 'compare' && !known ? 'lines' : ui.tab;
  const body = {
    lines: () => lines.length ? `<div class="lines">${lines.map((l) => lineCard(d, l, l.line === Number(n))).join('')}</div>` : `<section class="panel">${empty('No medicine lines were read', 'The whole page needs a person. Try a sharper, straighter photo if you have one.')}</section>`,
    compare: () => `<section class="panel"><h2>${wrong.length ? `The model alone gets ${plural(wrong.length, 'line')} wrong on this page` : 'The model alone gets this page right'}</h2>
      <p class="muted small" style="margin:.35rem 0 .75rem">This is a sample page, so the right answers are known.</p><div class="scroll-x"><table><thead><tr><th>Line</th><th>Model alone</th><th>Mandu Check</th></tr></thead><tbody>
      ${lines.map((l) => `<tr><td><b>${esc(l.medicine.name || l.as_read.name || '?')}</b>${modelWrong(l) ? `<div class="small muted">${esc(truthText(l.truth))}</div>` : ''}</td><td>${verdict(l, l.raw_decision)}</td><td>${verdict(l, l.decision)}</td></tr>`).join('')}</tbody></table></div></section>`,
    explain: () => explainHtml(d),
    history: () => `<section class="panel">${feed([...d.log.map((e) => ({ e }))])}<ul class="feed"><li>${icon('docs')}<div>Page checked in ${d.result.seconds}s: ${plural(d.result.summary.accept, 'line')} accepted, ${d.result.summary.review} sent to review<time>${when(d.created)}</time></div></li></ul></section>`,
    json: () => `<pre tabindex="0">${esc(JSON.stringify(d.result, null, 2))}</pre>`,
  }[tab]();
  return `<div class="spread"><div><a href="#/documents" class="small">Pages</a><div class="row" style="margin-top:.2rem"><h1>${esc(d.name)}</h1>${tag(...DOC_TAG[st])}</div></div>
      <div class="row"><button class="btn" data-act="print">${icon('print')}Print list</button><button class="btn" data-act="csv" data-id="${d.id}">${icon('down')}CSV</button><button class="btn danger" data-act="delete" data-id="${d.id}">${icon('trash')}Delete</button></div></div>
    <div class="cols"><div class="c5 sticky"><div class="viewer" data-viewer="${d.id}"></div></div>
      <div class="c7 stack"><div class="seg" role="group" aria-label="Show" style="justify-self:start">${[['lines', 'Lines'], ['explain', 'Explain'], ...(known ? [['compare', 'Compare']] : []), ['history', 'History'], ['json', 'JSON']].map(([k, t]) => `<button data-act="tab" data-k="${k}" aria-pressed="${tab === k}">${t}</button>`).join('')}</div>${body}</div></div>
    <section class="print"><h1>Medicine list: ${esc(d.name)}</h1><p>${st === 'ready' ? 'All lines decided.' : 'NOT COMPLETE. Lines marked “Needs review” or “Waiting for prescriber” have not been checked.'} Printed ${when(Date.now())}.</p>
      <table><thead><tr><th>Medicine</th><th>Directions</th><th>Status</th></tr></thead><tbody>${lines.filter((l) => lineState(d, l) !== 'left_out').map((l) => { const s = lineState(d, l), ok = s === 'accepted' || s === 'confirmed', v = finalValues(d, l), r = d.resolutions[l.line]; return `<tr><td>${ok ? medTitle(v) : esc(l.as_read.name || 'Name not read')}</td><td>${ok ? medSig(v) : 'See the original page'}</td><td>${LINE_TAG[s][2]}${s === 'confirmed' ? ` by ${esc(r.by)}` : ''}</td></tr>`; }).join('')}</tbody></table>
      <p>Decision support, not a medical device. ${d.tags.length ? 'SYNTHETIC SAMPLE.' : ''}</p></section>`;
}

/* ---------- Shell and routing ---------- */
const ui = { q: '', mq: '', status: 'all', tag: '', picked: new Set(), forSummary: new Set(), labs: new Map(), brief: null, age: '', all: false, tab: 'lines', lang: 'curl', text: '' };
const NAV = [['overview', 'home', 'Overview'], ['queue', 'queue', 'Review queue'], ['documents', 'docs', 'Pages'], ['summary', 'text', 'Doctor summary'], ['new', 'plus', 'Check pages'], ['read', 'camera', 'Read a document'], ['medicines', 'pill', 'Medicines and checks'], ['results', 'chart', 'Results'], ['api', 'code', 'API'], ['settings', 'gear', 'Settings']];
const route = () => { const [name, ...args] = location.hash.replace(/^#\/?/, '').split('/'); return { name: VIEWS[name] ? name : 'overview', args }; };
function shell() {
  const r = route().name, n = pendingLines().length;
  $('#side').innerHTML = `<a class="brand" href="/">${LOGO}Mandu Check</a><nav aria-label="Main">${NAV.map(([k, i, t]) => `<a href="#/${k}" ${k === r ? 'aria-current="page"' : ''}>${icon(i)}${t}${k === 'queue' && n ? `<span class="count num" aria-label="${n} waiting">${n}</span>` : ''}</a>`).join('')}</nav>
    <div class="foot"><div><span class="dot ${health ? 'on' : 'off'}"></span>${health ? (health.backend === 'cached' ? 'Running on saved readings' : `Running on ${esc(health.model || health.backend)}`) : 'Service not reachable'}</div><div>Not a medical device. A pharmacist checks every line that isn’t accepted.</div></div>`;
}
function render() {
  const { name, args } = route(), view = $('#view');
  const simulated = health?.answers_from === 'mock' ? `<div class="notice bad">${icon('alert')}<div>These readings are simulated to test the pipeline. They are not Patram’s, and say nothing about its accuracy.</div></div>` : '';
  const memory = db ? '' : `<div class="notice">${icon('alert')}<div>This browser isn’t letting the console store pages. Your work is lost when you close the tab.</div></div>`;
  view.innerHTML = simulated + memory + VIEWS[name](...args.map(decodeURIComponent));
  document.title = `${NAV.find((x) => x[0] === name)[2]} | Mandu Check`;
  for (const el of view.querySelectorAll('[data-viewer]')) {
    const d = docs.find((x) => x.id === el.dataset.viewer);
    mountViewer(el, imageOf(d), `Page ${d.name}`, d.id);
  }
}
function neighbour(by, afterRemoval) {
  const items = pendingLines(), { args: [id, n] } = route();
  const i = Math.max(0, items.findIndex((x) => x.d.id === id && x.l.line === Number(n)));
  if (afterRemoval) items.length > 1 || (by = 0);
  const t = items[(i + by + items.length) % items.length];
  return t ? `/${t.d.id}/${t.l.line}` : '';
}
function menu(open) {
  $('#side').classList.toggle('open', open);
  $('.scrim')?.remove();
  if (open) { const s = document.createElement('div'); s.className = 'scrim'; s.onclick = () => menu(false); document.body.append(s); $('#side a[aria-current]')?.focus(); }
}
let lastView = '';
addEventListener('hashchange', () => {
  menu(false); shell(); render();
  const { name, args } = route(), key = name + (name === 'documents' ? args[0] || '' : '');
  if (key !== lastView) { scrollTo(0, 0); $('#view').focus({ preventScroll: true }); }
  lastView = key;
  if (name === 'documents' && args[1]) $(`#line-${Number(args[1])}`)?.scrollIntoView({ block: 'nearest' });
});

/* ---------- Search and commands ---------- */
let hits = [], sel = 0;
function openPalette() {
  const d = $('#palette');
  d.innerHTML = '<input type="text" placeholder="Go to a page, medicine or command" aria-label="Search" role="combobox" aria-expanded="true" aria-controls="hits" autocomplete="off"><ul id="hits" role="listbox"></ul>';
  const input = $('input', d);
  input.oninput = () => { sel = 0; fill(input.value); };
  fill('');
  if (!d.open) d.showModal();
}
function fill(q) {
  q = q.trim().toLowerCase();
  const all = [...NAV.map(([k, i, t]) => ({ icon: i, text: t, side: 'Go to', run: () => go('#/' + k) })),
    { icon: 'down', text: 'Export all lines as CSV', side: 'Command', run: () => exportCsv(docs, 'mandu-check') },
    { icon: 'gear', text: 'Switch between light and dark', side: 'Command', run: () => { const dark = setting('mandu_theme') ? setting('mandu_theme') === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches; setting('mandu_theme', dark ? 'light' : 'dark'); applyTheme(); render(); } },
    ...docs.map((d) => ({ icon: 'docs', text: d.name, more: d.result.lines.map((l) => finalValues(d, l).name).join(', '), side: DOC_TAG[docState(d)][2], run: () => go('#/documents/' + d.id) }))];
  hits = all.filter((x) => (x.text + ' ' + (x.more || '')).toLowerCase().includes(q)).slice(0, 30);
  $('#hits').innerHTML = hits.map((x, i) => `<li role="option" id="hit${i}" data-i="${i}" aria-selected="${i === sel}">${icon(x.icon)}<span>${esc(x.text)}${q && x.more ? `<span class="muted small"> ${esc(x.more)}</span>` : ''}</span><small>${x.side}</small></li>`).join('') || '<li class="muted">No match</li>';
  $('#palette input').setAttribute('aria-activedescendant', hits.length ? 'hit' + sel : '');
}
$('#palette').addEventListener('keydown', (e) => {
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault();
    if (!hits.length) return;
    sel = (sel + (e.key === 'ArrowDown' ? 1 : -1) + hits.length) % hits.length;
    fill($('#palette input').value);
    $('#hit' + sel).scrollIntoView({ block: 'nearest' });
  } else if (e.key === 'Enter' && hits[sel]) { e.preventDefault(); $('#palette').close(); hits[sel].run(); }
});
$('#palette').addEventListener('click', (e) => {
  const li = e.target.closest('[data-i]');
  if (e.target === $('#palette')) $('#palette').close();
  else if (li) { $('#palette').close(); hits[li.dataset.i].run(); }
});

/* ---------- Events ---------- */
const copy = (text) => navigator.clipboard.writeText(text).then(() => toast('Copied'), () => toast('Copying is blocked in this browser. Select the text instead.'));
const lineOf = (el) => { const c = el.closest('[data-line]'), d = docs.find((x) => x.id === c.dataset.doc); return [d, d.result.lines.find((l) => l.line === Number(c.dataset.line))]; };
const ACT = {
  sumpick: (b) => { ui.forSummary.has(b.dataset.id) ? ui.forSummary.delete(b.dataset.id) : ui.forSummary.add(b.dataset.id); render(); },
  labpick: async (b) => {
    const id = b.dataset.id;
    if (ui.labs.delete(id)) return render();
    b.disabled = true;
    try { await addLab(id, await sampleBlob(id)); } catch (e) { toast(e.message); render(); }
  },
  summarise: async (b) => {
    if (!$('#age').reportValidity()) return;
    const body = summaryBody();
    b.disabled = true; b.textContent = 'Preparing the summary';
    try { ui.brief = { body, res: await api('/v1/summary', body) }; } catch (e) { toast(e.message); }
    if (route().name === 'summary') render();
  },
  menu: () => menu(true), palette: openPalette, starter: () => { loadStarter(); render(); },
  leave: (b) => decide(...lineOf(b), 'left_out'), wait: (b) => decide(...lineOf(b), 'waiting'),
  reopen: async (b) => { const [d, l] = lineOf(b); await decide(d, l, 'reopened'); if (lineState(d, l) === 'pending') go(`#/documents/${d.id}/${l.line}`); },
  pick: (b) => go('#/queue' + b.dataset.to), step: (b) => go('#/queue' + neighbour(Number(b.dataset.by))),
  role: (b) => { ui.role = b.dataset.k; setting('mandu_role', ui.role); render(); },
  status: (b) => { ui.status = b.dataset.k; render(); }, tab: (b) => { ui.tab = b.dataset.k; render(); }, lang: (b) => { ui.lang = b.dataset.k; render(); },
  tag: (b) => { ui.tag = b.dataset.k; ui.all = false; render(); }, allsamples: () => { ui.all = true; render(); },
  sample: (b) => { ui.picked.has(b.dataset.id) ? ui.picked.delete(b.dataset.id) : ui.picked.add(b.dataset.id); render(); },
  runsamples: () => { addJobs(samples.filter((s) => ui.picked.has(s.id)).map((s) => ({ name: s.id, sample: s }))); ui.picked.clear(); render(); $('#jobs').scrollIntoView({ block: 'center' }); },
  csv: (b) => { const d = docs.find((x) => x.id === b.dataset.id); exportCsv(d ? [d] : docs, d ? d.name : 'mandu-check'); },
  json: () => download('mandu-check.json', JSON.stringify(docs.map(({ image, ...d }) => d), null, 2), 'application/json'),
  print: () => print(),
  delete: async (b) => {
    const d = docs.find((x) => x.id === b.dataset.id);
    try { await remove(d.id); } catch { toast('The page could not be deleted. Try again.'); return; }
    go('#/documents'); shell();
    toast('Page deleted', async () => { docs.push(d); docs.sort((x, y) => y.created - x.created); await save(d).catch(() => toast('The page is back, but this browser could not store it')); shell(); render(); });
  },
  wipe: async () => {
    if (!await ask({ title: 'Delete all pages?', text: `This removes ${plural(docs.length, 'page')} and every decision on them from this browser. It can’t be undone.`, ok: 'Delete all pages', danger: true })) return;
    try { if (db) await req(store('readwrite').clear()); } catch { toast('The pages could not be deleted. Try again.'); return; }
    docs = []; jobs = jobs.filter((j) => j.state !== 'done'); channel?.postMessage(1); shell(); render(); toast('All pages deleted');
  },
  theme: (b) => { setting('mandu_theme', b.dataset.k); applyTheme(); render(); },
  preset: (b) => { $('#readform textarea').value = b.textContent; }, copytext: () => copy(ui.text), copycode: () => copy($('#code').textContent),
};
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-act]');
  if (!b || b.disabled) return;
  const { act, k, id } = b.dataset, focused = document.activeElement === b;
  ACT[act](b);
  // A re-render replaces the button: keep keyboard focus on its successor.
  if (focused && !b.isConnected) $(`[data-act="${act}"]${k !== undefined ? `[data-k="${k}"]` : ''}${id ? `[data-id="${id}"]` : ''}`)?.focus({ preventScroll: true });
});
document.addEventListener('submit', async (e) => {
  const f = e.target;
  if (f.dataset.line) { e.preventDefault(); submitLine(f); }
  if (f.id === 'readform') {
    e.preventDefault();
    const b = f.querySelector('button:not([type])'), fd = new FormData(f);
    if (!fd.get('prompt')) fd.delete('prompt');
    b.disabled = true; b.textContent = 'Reading the page';
    try { ui.text = (await api('/v1/read', fd)).text; if (route().name === 'read') render(); }
    catch (err) { toast(err.message); b.disabled = false; b.textContent = 'Read page'; }
  }
});
document.addEventListener('input', (e) => {
  if (e.target.id === 'age') { // no re-render: it would replace the button under a click. The old summary goes, since it was for another age.
    const v = e.target.value; ui.age = /^\d+$/.test(v) && Number(v) <= 120 ? v : '';
    e.target.setCustomValidity(v && !ui.age ? 'Enter whole years, 0 to 120.' : ''); e.target.reportValidity();
    ui.brief = null; $('.view > .print')?.remove(); $('.c7.stack').innerHTML = '<section class="panel"><p class="muted">Press Summarise to use this age.</p></section>';
  }
  const id = e.target.id;
  if (id === 'q' || id === 'mq') { ui[id] = e.target.value; const at = e.target.selectionStart; render(); const n = $('#' + id); n.focus(); n.setSelectionRange(at, at); }
  if (e.target.name === 'name' && e.target.form?.dataset.line) {
    const m = rules.medicines[e.target.value];
    $('#strengths').innerHTML = (m?.strengths || []).map((s) => `<option value="${esc(s)}">`).join('');
  }
});
document.addEventListener('change', (e) => {
  if (e.target.id === 'labfile' && e.target.files[0]) addLab(e.target.files[0].name, e.target.files[0]);
  if (e.target.id === 'files' || e.target.id === 'photo') { addFiles(e.target.files); e.target.value = ''; }
  if (e.target.dataset.set) { setting(e.target.dataset.set, e.target.value.trim()); toast('Saved'); }
});
const hasFiles = (e) => e.dataTransfer?.types.includes('Files');
document.addEventListener('dragover', (e) => { if (hasFiles(e)) { e.preventDefault(); $('#drop')?.classList.add('over'); } });
document.addEventListener('dragleave', (e) => { if (!e.relatedTarget) $('#drop')?.classList.remove('over'); });
document.addEventListener('drop', (e) => { if (hasFiles(e)) { e.preventDefault(); $('#drop')?.classList.remove('over'); addFiles(e.dataTransfer.files); } });
document.addEventListener('paste', (e) => { if (e.clipboardData.files.length && !e.target.closest?.('input, textarea')) addFiles(e.clipboardData.files); });
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); if (!$('#ask').open) openPalette(); return; }
  if (e.key === 'Escape') menu(false);
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input, select, textarea, dialog')) return;
  const k = e.key.toLowerCase();
  if (k === 'n') go('#/new');
  if ((k === 'j' || k === 'k') && route().name === 'queue' && pendingLines().length) go('#/queue' + neighbour(k === 'j' ? 1 : -1));
});

/* ---------- Start ---------- */
$('.menu').innerHTML = icon('menu');
$('.search').innerHTML = `${icon('search')}Search<kbd>Ctrl K</kbd>`;
$('#newbtn').innerHTML = `${icon('plus')}<span>Check pages</span>`;
$('#newbtn').setAttribute('aria-label', 'Check pages');
await openDb().then(loadDocs).catch(() => { db = null; });
const got = await Promise.allSettled([api('/v1/health'), api('/v1/samples?limit=150'), api('/v1/rules'), api('/v1/results'), api('/v1/samples?profile=lab_report&limit=6')]);
[health, samples, rules, results, labSamples] = got.map((r, i) => (r.status === 'fulfilled' ? r.value : [null, [], rules, null, []][i]));
samples = samples.samples || []; labSamples = labSamples.samples || [];
shell(); render();
lastView = route().name;
