import { FOOD } from './logic.js';

export const $ = (s, el = document) => el.querySelector(s);
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
export const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`;
export const pct = (x, d = 1) => (100 * x).toFixed(d) + '%';

const PATHS = {
  home: '<path d="M4 13h6V4H4zM14 20h6v-9h-6zM4 20h6v-3H4zM14 7h6V4h-6z"/>',
  queue: '<path d="M4 6h10M4 12h7M4 18h7M14 16l2.5 2.5L21 14"/>',
  docs: '<path d="M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  text: '<path d="M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4M8 9h8M8 12h8M8 15h5"/>',
  pill: '<path d="M10.5 20.5a5 5 0 0 1-7-7l10-10a5 5 0 0 1 7 7zM8.5 8.5l7 7"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M21 20H3"/>',
  code: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/>',
  gear: '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  alert: '<path d="M12 4l9 16H3zM12 10v4M12 17v.01"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3 2"/>',
  undo: '<path d="M9 7L4 12l5 5M4 12h10a6 6 0 0 1 6 6"/>',
  down: '<path d="M12 4v11M7 11l5 5 5-5M4 20h16"/>',
  up: '<path d="M12 16V5M7 9l5-5 5 5M4 20h16"/>',
  print: '<path d="M7 9V4h10v5M7 17H4V9h16v8h-3M7 14h10v6H7z"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
  minus: '<path d="M5 12h14"/>',
  fit: '<path d="M4 9V4h5M20 15v5h-5M15 4h5v5M9 20H4v-5"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.5"/>',
  camera: '<path d="M4 8h4l1.5-3h5L16 8h4v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8v.01"/>',
};
export const icon = (n) => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${PATHS[n]}</svg>`;
export const LOGO = `<svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#2b46c2"/><path d="M8 17l5.5 5.5L24 10" fill="none" stroke="#fff" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
export const tag = (kind, name, label) => `<span class="tag ${kind}">${icon(name)}${esc(label)}</span>`;

const read = (k) => { try { return localStorage.getItem(k) || ''; } catch { return ''; } };
export const setting = (k, v) => {
  if (v === undefined) return read(k);
  try { v ? localStorage.setItem(k, v) : localStorage.removeItem(k); } catch { /* private window: lasts for this page only */ }
};
export function applyTheme() {
  const t = setting('mandu_theme');
  if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
}
applyTheme();

export async function api(path, body) {
  const key = setting('mandu_key');
  let r;
  try {
    r = await fetch(path, body ? { method: 'POST', body, headers: { ...(typeof body === 'string' ? { 'Content-Type': 'application/json' } : {}), ...(key ? { 'X-API-Key': key } : {}) } } : {});
  } catch { throw new Error('The service is not reachable. Check that it is running, then try again.'); }
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) throw new Error('This service needs an API key. Add it in Settings.');
  if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : `The service answered with an error (${r.status}).`);
  return j;
}
export async function checkPage(blob, name, profile = 'prescription') {
  const fd = new FormData();
  fd.append('file', blob, name);
  return api(`/v1/check?profile=${profile}`, fd);
}
export async function sampleBlob(id) {
  const r = await fetch(`/v1/samples/${id}/image`);
  if (!r.ok) throw new Error(`Sample ${id} could not be loaded.`);
  return new Blob([await r.arrayBuffer()], { type: 'image/jpeg' });
}

const gap = (t) => `<span class="gap">${t}</span>`;
export const medTitle = (v) => `${esc(v.name) || gap('Name not read')} ${v.strength ? esc(`${v.strength} ${v.unit}`) : gap('strength not read')}`;
export const medSig = (v) => [
  v.frequency ? esc(v.frequency) : gap('dose pattern not read'),
  v.duration_days ? esc(plural(Number(v.duration_days), 'day')) : gap('days not read'),
  v.timing ? esc(FOOD[v.timing] || v.timing) : gap('food note not read'),
].join(', ');

/** What a sample page really says about a line, for pages whose answers are known. */
export function truthText(t) {
  const L = { name: 'medicine', strength: 'strength', unit: 'unit', frequency: 'dose pattern', duration_days: 'days', timing: 'food note' };
  const e = Object.entries(t.expected);
  if (e.length) return 'The page says ' + e.map(([f, v]) => `${L[f]}: ${f === 'timing' ? (FOOD[v] || v).toLowerCase() : v}`).join(', ');
  return { 'crossed out': 'This line is crossed out', 'smudged field': 'The strength is smudged and cannot be read',
    'blank field': 'The duration is blank on the page' }[t.error] || 'This line is not on the page';
}
/** Label for a decision, marked wrong where the sample's known answer says so. */
export function verdict(l, d) {
  if (d === 'accept') return l.truth && !l.truth.correct ? tag('bad', 'x', 'Accepted, wrong') : tag('good', 'check', 'Accepted');
  if (d === 'drop') {
    return l.truth && !['crossed out', 'line not on the page'].includes(l.truth.error)
      ? tag('bad', 'x', 'Left out, wrong') : tag('', 'minus', 'Left out');
  }
  return tag('warn', 'eye', 'Sent to pharmacist');
}
