import { $, api, checkPage, esc, medSig, medTitle, pct, plural, sampleBlob, truthText, verdict } from './common.js';
import { modelWrong } from './logic.js';

const PAGES = [['rx_119', 'Smudged'], ['rx_014', 'Food note'], ['rx_012', 'Crossed out'], ['rx_129', 'Clean print']];
const cache = {};
let page = PAGES[0][0], mode = 'raw';

$('#pages').innerHTML = PAGES.map(([id, label]) => `<button data-page="${id}">${label}</button>`).join('');
$('#snippet').textContent = `curl -X POST "${location.origin}/v1/check" \\
  -H "X-API-Key: YOUR_KEY" \\
  -F "file=@prescription.jpg"

{
  "decision": "review",
  "reasons": ["the reader marked unclear: strength"],
  "medicine": { "name": "Amoxicillin", "strength": null }
}`;

async function show() {
  document.querySelectorAll('[data-page]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.page === page));
  document.querySelectorAll('[data-mode]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.mode === mode));
  const id = page;
  $('#page').src = `/v1/samples/${id}/image`;
  $('#page').alt = `Synthetic sample prescription, ${PAGES.find((p) => p[0] === id)[1].toLowerCase()}`;
  const slow = setTimeout(() => { if (id === page) { $('#verdict').textContent = 'Reading the page…'; $('#lines').innerHTML = ''; } }, 120);
  try {
    cache[id] ??= checkPage(await sampleBlob(id), id + '.jpg');
    const r = await cache[id];
    if (id === page) draw(r);
  } catch (e) {
    delete cache[id];
    if (id !== page) return;
    $('#verdict').textContent = e.message;
    $('#lines').innerHTML = '';
  } finally { clearTimeout(slow); }
}

function draw(r) {
  const wrong = r.lines.filter(modelWrong).length;
  const review = r.lines.filter((l) => l.decision !== 'accept').length;
  $('#verdict').textContent = mode === 'raw'
    ? (wrong ? `The model alone gets ${plural(wrong, 'line')} wrong here, and says nothing.` : 'The model alone gets this page right.')
    : (review ? `Mandu Check sends ${plural(review, 'line')} to the pharmacist and says why.` : 'Mandu Check accepts every line on this page.');
  $('#lines').innerHTML = r.lines.map((l) => {
    const m = l.medicine, d = mode === 'raw' ? l.raw_decision : l.decision;
    const why = mode === 'raw' ? (modelWrong(l) ? [truthText(l.truth)] : []) : l.reasons;
    return `<article class="line"><div class="head"><div><div class="med">${medTitle(m)}</div>
      <div class="sig">${medSig({ ...m, timing: m.food_timing })}</div></div>${verdict(l, d)}</div>
      ${why.length ? `<ul class="why">${why.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}</article>`;
  }).join('');
  $('#source').textContent = r.backend.answers_from === 'mock'
    ? 'Simulated readings used to test the pipeline. They are not Patram’s.'
    : r.backend.answers_from === 'patram' ? 'Real Patram 1.5 readings of synthetic sample pages, checked live by this service.' : 'Synthetic sample pages, read live by this service.';
}

document.querySelector('.demo').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.page) page = b.dataset.page; else mode = b.dataset.mode;
  show();
});

async function results() {
  const box = $('#results');
  try {
    const j = await api('/v1/results');
    if (!j.available) { box.innerHTML = '<p class="muted" style="margin-top:2rem">No real run has been scored yet. Simulated numbers are never shown here.</p>'; return; }
    const { raw, full } = j.levels;
    languages(j.by_note_language);
    box.innerHTML = `<div class="proof">
      <div><strong class="num">${raw.silent_errors}</strong><h3>Patram alone</h3><p>Silent errors in ${raw.accepted} accepted lines.</p></div>
      <div><strong class="num">${full.silent_errors}</strong><h3>With Mandu Check</h3><p>Silent errors in ${full.accepted} accepted lines, at ${pct(full.coverage)} coverage.</p></div></div>
      <p class="muted" style="margin-top:2.5rem;max-width:70ch">Measured on held-out synthetic pages with thresholds frozen beforehand.
      ${full.silent_errors ? '' : `No errors in ${full.accepted} lines is not proof of a zero error rate: the true rate could still be up to about ${pct(1 - 0.05 ** (1 / full.accepted))}.`}
      <a href="app.html#/results">Full results</a></p>`;
  } catch (e) { box.innerHTML = `<p class="muted" style="margin-top:2rem">${esc(e.message)}</p>`; }
}
function languages(by) {
  const rows = [['telugu', 'Telugu'], ['hindi', 'Hindi'], ['english', 'English']].filter(([k]) => by?.[k]);
  if (!by?.telugu || by.telugu.full.silent_errors || by.hindi?.full.silent_errors) return; // the headline has to stay true
  const t = by.telugu, cell = (x) => (x.accepted ? `${x.silent_errors} of ${x.accepted}` : 'None accepted');
  $('#langtext').textContent = `On lines with a Telugu food note, Patram alone accepted ${t.raw.accepted} and got ${t.raw.silent_errors} of them wrong. Mandu Check stopped every one.`;
  $('#langtable').innerHTML = `<table><thead><tr><th>Food note</th><th class="r">Lines</th><th class="r">Patram alone, wrong</th><th class="r">Mandu Check, wrong</th></tr></thead><tbody>
    ${rows.map(([k, n]) => `<tr><td><b>${n}</b></td><td class="r num">${by[k].lines}</td><td class="r num">${cell(by[k].raw)}</td><td class="r num">${cell(by[k].full)}</td></tr>`).join('')}</tbody></table>`;
  $('#langnote').textContent = t.full.accepted ? '' : 'Every Telugu line went to a pharmacist. That is safe, but it is not automation yet.';
  $('#languages').hidden = false;
}
show();
results();
