// The same checked page, explained for the person reading it. No DOM in here, so
// `node tests/test_roles.mjs` can check it. Every value is plain text: escape it when rendering.
//
// Rule: a value nobody has proven or confirmed is never shown to a patient, and is always
// labelled as unconfirmed for everyone else.
import { FIELD_LABEL, finalValues, flagged, isCrossedOut, lineState } from './logic.js';

export const ROLES = { patient: 'Patient', shop: 'Medical shop', doctor: 'Doctor', auditor: 'Auditor' };

const CODES = {
  OD: ['Once a day', 1], BD: ['Twice a day', 2], TDS: ['Three times a day', 3], QID: ['Four times a day', 4],
  HS: ['At bedtime', 1], SOS: ['Only when needed', null], STAT: ['One time, straight away', null],
};

/** '1-0-1' -> { text: '1 in the morning, 1 at night', perDay: 2 }. perDay is null when it isn't fixed. */
export function dose(pattern) {
  const p = String(pattern || '').toUpperCase();
  if (CODES[p]) return { text: CODES[p][0], perDay: CODES[p][1] };
  if (!/^\d(-\d){2,3}$/.test(p)) return null;
  const n = p.split('-').map(Number), perDay = n.reduce((a, b) => a + b, 0);
  const at = n.length === 3 ? ['in the morning', 'in the afternoon', 'at night'] : ['in the morning', 'at noon', 'in the evening', 'at night'];
  return perDay ? { text: n.map((x, i) => x && `${x} ${at[i]}`).filter(Boolean).join(', '), perDay } : null;
}

/** How many to hand over, or null when it can't be worked out from the page. */
export function quantity(v, medicines) {
  const med = medicines[v.name], d = dose(v.frequency), days = Number(v.duration_days);
  // The list holds tablets and capsules only. Anything else may be a liquid, so it isn't counted.
  if (!med || med.unit !== v.unit || !med.strengths.includes(String(v.strength)) || !d?.perDay || !days) return null;
  const n = d.perDay * days, one = med.forms.length === 1 && { Tab: 'tablet', Cap: 'capsule' }[med.forms[0]];
  return `${n} ${one ? one + (n === 1 ? '' : 's') : 'tablets or capsules'}`;
}

const FOOD_TEXT = { after_food: 'After eating', before_food: 'Before eating', none: 'The page does not say. Ask your pharmacist.' };
const days = (n) => `${n} ${Number(n) === 1 ? 'day' : 'days'}`;
const strength = (v) => `${v.name} ${v.strength} ${v.unit}`;
const written = (l, f) => {
  const a = l.as_read, x = { strength: [a.strength, a.unit].filter(Boolean).join(' '), duration_days: a.duration }[f] ?? a[f];
  return x === null || x === undefined || x === '' ? '' : String(x);
};
const settled = (st) => st === 'accepted' || st === 'confirmed';

const question = {
  name: 'Which medicine is this?', strength: 'What strength?', frequency: 'How many, and at what times of day?',
  duration_days: 'For how many days?', timing: 'Before or after food?',
};
/** Fields to clear up: those a check doubted, and those with no usable value. */
const doubts = (l) => Object.keys(question).filter((f) => flagged(l).has(f) || (l.medicine[f === 'timing' ? 'food_timing' : f] ?? '') === '');
/** What has to be asked about a line that is still open. */
export function questions(l) {
  const q = doubts(l).map((f) => question[f]);
  if (isCrossedOut(l)) return ['Is this line cancelled, or only smudged?', ...q];
  return q.length ? q : ['Is this whole line right?'];
}

const VIEW = {
  patient(doc, l, st, v, medicines) {
    const title = `Line ${l.line} on your page`;
    if (st === 'left_out') return { title, status: ['', 'minus', 'Not to be taken'], rows: [], note: 'A person checked this line and left it out. Don’t take a medicine because of it.' };
    if (!settled(st)) {
      return { title, status: ['warn', 'alert', 'Ask first'], rows: [],
        note: 'We could not read this line with certainty, so we are not guessing. Don’t take this medicine until your pharmacist or doctor has confirmed it.' };
    }
    const d = dose(v.frequency);
    return { title: strength(v), status: ['good', 'check', st === 'confirmed' ? 'Confirmed by a person' : 'Read clearly'], rows: [
      ['When to take it', d ? d.text : 'Ask your pharmacist'], ['With food?', FOOD_TEXT[v.timing] || FOOD_TEXT.none],
      ['For how long', days(v.duration_days)], ['How many in total', quantity(v, medicines) || 'Ask your pharmacist']] };
  },
  shop(doc, l, st, v, medicines) {
    if (st === 'left_out') return { title: l.as_read.name || `Line ${l.line}`, status: ['', 'minus', 'Do not give'], rows: [], note: 'This line was left out after a person looked at the page.' };
    if (!settled(st)) {
      return { title: `${l.as_read.name || 'Name not read'} (not confirmed)`, status: ['bad', 'x', st === 'waiting' ? 'Wait for the doctor' : 'Do not give yet'],
        rows: questions(l).map((q) => ['Find out', q]), note: 'Look at the page itself. If it is still unclear, call the doctor.' };
    }
    const d = dose(v.frequency);
    return { title: strength(v), status: ['good', 'check', 'Can be prepared'], rows: [
      ['Give', quantity(v, medicines) || 'Work out the count from the page'], ['Label: when', d ? `${d.text} (${v.frequency})` : v.frequency],
      ['Label: food', v.timing === 'none' ? 'Nothing written on the page' : FOOD_TEXT[v.timing]], ['Label: days', days(v.duration_days)]] };
  },
  doctor(doc, l, st, v) {
    if (st === 'left_out') return { title: l.as_read.name || `Line ${l.line}`, status: ['', 'minus', 'Left out'], rows: [], note: 'The reviewer treated this line as not prescribed. Tell them if that is wrong.' };
    if (!settled(st)) {
      return { title: `Line ${l.line}: ${l.as_read.name || 'name not read'}`, status: ['warn', 'eye', 'Needs your answer'],
        rows: [...questions(l).map((q) => ['Please answer', q]), ...doubts(l).map((f) => [`${FIELD_LABEL[f]} looked like`, written(l, f) || 'Nothing readable'])],
        note: isCrossedOut(l) ? 'The model read this line as crossed out. It can mistake a smudge for that.' : '' };
    }
    const d = dose(v.frequency);
    return { title: strength(v), status: ['good', 'check', 'Understood'], rows: [
      ['Understood as', `${d ? d.text : v.frequency}, for ${days(v.duration_days)}`], ['Food', v.timing === 'none' ? 'Nothing written on the page' : FOOD_TEXT[v.timing]]] };
  },
  auditor(doc, l, st, v) {
    const r = (doc.resolutions || {})[l.line], by = r && r.action !== 'reopened';
    const two = Object.entries(l.second_reading || {}).map(([f, t]) => `${f.replace('_', ' ')}: ${t}`).join('; ');
    const one = Object.keys(question).map((f) => `${FIELD_LABEL[f].toLowerCase()}: ${written(l, f) || 'nothing'}`).join('; ');
    return { title: `Line ${l.line}: ${settled(st) ? strength(v) : l.as_read.name || 'name not read'}`,
      status: settled(st) ? ['good', 'check', st === 'confirmed' ? 'Confirmed by a person' : 'Accepted automatically']
        : st === 'left_out' ? ['', 'minus', 'Left out by a person'] : ['warn', 'eye', st === 'waiting' ? 'Waiting for the doctor' : 'Open'],
      rows: [['Who decided', by ? `${r.by}, ${r.at}` : st === 'accepted' ? 'Automatic: every check passed' : 'Nobody yet'],
        ['Why it was stopped', l.reasons.join('; ') || (l.decision === 'accept' ? 'It was not stopped' : 'No reason recorded')],
        ['First reading', one], ['Second reading', two || 'Not asked'],
        ['Patram alone', { accept: 'Would accept it', drop: 'Would leave it out' }[l.raw_decision] || 'Would ask a person'],
        ...(l.truth ? [['Known answer', l.truth.correct ? 'The reading was right' : `The reading was wrong or incomplete: ${l.truth.error}`]] : [])] };
  },
};

const INTRO = {
  patient: 'What your page says, in plain words. This is not medical advice: follow your doctor and pharmacist.',
  shop: 'What can be prepared, how many to give, and what must be cleared up first. Check each pack against the page.',
  doctor: 'What was understood from your prescription, and what needs your answer.',
  auditor: 'How each line was decided, by whom and on what evidence.',
};

export function explain(role, doc, medicines) {
  const lines = doc.result.lines, states = lines.map((l) => lineState(doc, l));
  const n = (k) => states.filter((s) => s === k).length, open = n('pending') + n('waiting');
  const t = doc.result.thresholds || {}, b = doc.result.backend || {};
  return {
    intro: INTRO[role],
    alert: !lines.length ? 'No medicine lines could be read. The whole page needs a person.'
      : open ? `This list is not complete: ${open} of ${lines.length} ${lines.length === 1 ? 'line' : 'lines'} still ${open === 1 ? 'needs' : 'need'} a person.` : '',
    facts: role !== 'auditor' ? [] : [
      ['Lines', `${n('accepted')} accepted automatically, ${n('confirmed')} confirmed, ${n('left_out')} left out, ${open} open`],
      ['Checked', new Date(doc.created).toISOString()], ['Readings from', b.note || b.model || b.backend || 'Unknown'],
      ['Limits used', `name match ${t.name_min_ratio}, lead over the next name ${t.name_min_margin}, second-reading confidence ${doc.result.confidence_checks ? t.pass2_min_prob : 'not available'}`],
      ['Page fingerprint (SHA-256)', doc.result.document_sha256]],
    cards: lines.map((l, i) => VIEW[role](doc, l, states[i], finalValues(doc, l), medicines)),
  };
}
