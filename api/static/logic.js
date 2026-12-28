// Review rules with no DOM in them, so `node tests/test_site.mjs` can check them.

export const FOOD = { after_food: 'After food', before_food: 'Before food', none: 'No food note' };
export const FIELD_LABEL = {
  name: 'Medicine', strength: 'Strength', unit: 'Unit', frequency: 'Dose pattern',
  duration_days: 'Days', timing: 'Food note',
};

const CATEGORIES = [
  [/crossed out/, 'Crossed out'],
  [/food instruction/, 'Food note not understood'],
  [/duration missing|duration is blank/, 'Duration missing'],
  [/differently twice/, 'Two readings disagree'],
  [/low confidence/, 'Low confidence'],
  [/not a known medicine|more than one medicine/, 'Medicine name in doubt'],
  [/not a usual strength/, 'Unusual strength'],
  [/unclear|blank|missing|could not be parsed|no second reading|not understood/, 'Unclear or missing field'],
];
export const category = (reason) => (CATEGORIES.find(([re]) => re.test(reason)) || [0, 'Other'])[1];

/** Fields a reviewer must fill in from the page, because a check raised a doubt about them. */
export function flagged(line) {
  const out = new Set();
  for (const r of line.reasons) {
    if (/crossed out/.test(r)) continue;
    if (/^name |name missing|unclear:.*\bname\b/.test(r)) out.add('name');
    if (/strength/.test(r)) out.add('strength');
    if (/dose pattern|frequency/.test(r)) out.add('frequency');
    if (/duration/.test(r)) out.add('duration_days');
    if (/food instruction|timing/.test(r)) out.add('timing');
  }
  return out;
}

export const isCrossedOut = (line) => line.reasons.some((r) => /crossed out/.test(r));

/** accepted | pending | confirmed | left_out | waiting */
export function lineState(doc, line) {
  const r = (doc.resolutions || {})[line.line];
  if (r) return r.action === 'reopened' ? 'pending' : r.action;
  return line.decision === 'accept' ? 'accepted' : 'pending';
}

export function docState(doc) {
  const lines = doc.result.lines;
  if (!lines.length) return 'unreadable';
  const st = lines.map((l) => lineState(doc, l));
  return st.includes('pending') ? 'review' : st.includes('waiting') ? 'waiting' : 'ready';
}

/** The values a line ends up with: the pharmacist's if there are any, otherwise what was read. */
export function finalValues(doc, line) {
  const r = (doc.resolutions || {})[line.line];
  if (r && r.action === 'confirmed') return r.values;
  const m = line.medicine, a = line.as_read;
  return {
    name: m.name || a.name || '', strength: m.strength ?? a.strength ?? '', unit: m.unit || a.unit || '',
    frequency: m.frequency || a.frequency || '', duration_days: m.duration_days ?? '', timing: m.food_timing || '',
  };
}

/** Checked pages in the shape /v1/summary takes: a person's decision wins over the automatic one. */
export function summaryPages(docs) {
  return docs.map((d) => ({ name: d.name, lines: d.result.lines.map((l) => {
    const st = lineState(d, l), v = finalValues(d, l), text = (x) => (x === '' || x === null || x === undefined ? null : String(x));
    return { line: l.line, decision: { accepted: 'accept', pending: 'review' }[st] || st, reasons: l.reasons,
      medicine: { name: text(v.name), strength: text(v.strength), unit: text(v.unit), frequency: text(v.frequency),
        duration_days: Number(v.duration_days) || null, food_timing: text(v.timing) } };
  }) }));
}

/** What the form starts with. Fields in doubt start empty, so nothing is confirmed by habit. */
export function prefill(line) {
  const m = line.medicine, f = flagged(line);
  const v = {
    name: line.as_read.name || m.name, strength: m.strength, unit: m.unit, frequency: m.frequency,
    duration_days: m.duration_days, timing: m.food_timing,
  };
  for (const k of f) v[k] = null;
  return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, x ?? '']));
}

/** Errors block a confirmation. Warnings need a second press. */
export function validate(v, medicines) {
  const errors = {}, warnings = [];
  if (!v.name.trim()) errors.name = 'Enter the medicine name.';
  if (!/^\d+(\.\d+)?$/.test(String(v.strength).trim()) || Number(v.strength) <= 0) errors.strength = 'Enter the strength as a number.';
  if (!v.unit) errors.unit = 'Choose a unit.';
  if (!/^(\d(-\d){2,3}|OD|BD|TDS|QID|HS|SOS|STAT)$/i.test(v.frequency.trim())) errors.frequency = 'Use a pattern like 1-0-1, or OD, BD, TDS, QID, HS, SOS.';
  const d = Number(v.duration_days);
  if (!Number.isInteger(d) || d < 1 || d > 365) errors.duration_days = 'Enter whole days, 1 to 365.';
  if (!v.timing) errors.timing = 'Choose what the page says.';
  if (!errors.name && !errors.strength && !errors.unit) {
    const key = Object.keys(medicines).find((k) => k.toLowerCase() === v.name.trim().toLowerCase());
    if (!key) warnings.push(`${v.name.trim()} is not in the medicine list.`);
    else if (medicines[key].unit !== v.unit || !medicines[key].strengths.includes(String(v.strength).trim())) {
      warnings.push(`${v.strength} ${v.unit} is not a usual strength of ${key}.`);
    }
  }
  return { errors, warnings };
}

export function stats(docs) {
  const s = { docs: docs.length, lines: 0, accepted: 0, pending: 0, waiting: 0, resolved: 0,
    known: 0, modelWrong: 0, slipped: 0, reasons: {} };
  for (const d of docs) for (const l of d.result.lines) {
    const st = lineState(d, l);
    s.lines++;
    if (l.decision === 'accept') s.accepted++;
    if (st === 'pending') s.pending++;
    else if (st === 'waiting') s.waiting++;
    else if (st !== 'accepted') s.resolved++;
    for (const c of new Set(l.reasons.map(category))) s.reasons[c] = (s.reasons[c] || 0) + 1;
    if (l.truth) {
      s.known++;
      if (modelWrong(l)) s.modelWrong++;
      if (l.decision === 'accept' && !l.truth.correct) s.slipped++;
    }
  }
  return s;
}

/** On pages with known answers: the model alone would accept a wrong line, or lose a real medicine. */
export function modelWrong(l) {
  if (!l.truth) return false;
  if (l.raw_decision === 'accept') return !l.truth.correct;
  return l.raw_decision === 'drop' && !['crossed out', 'line not on the page'].includes(l.truth.error);
}

// A leading = + - @ would run as a formula when the file is opened in a spreadsheet.
const cell = (x) => {
  let s = String(x ?? '');
  if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};
export function toCsv(docs) {
  const rows = [['document', 'line', 'status', 'medicine', 'strength', 'unit', 'dose_pattern', 'days', 'food_note', 'reviewed_by', 'reviewed_at', 'reasons']];
  for (const d of docs) for (const l of d.result.lines) {
    const v = finalValues(d, l), r = (d.resolutions || {})[l.line] || {};
    rows.push([d.name, l.line, lineState(d, l), v.name, v.strength, v.unit, v.frequency, v.duration_days, v.timing, r.by, r.at, l.reasons.join('; ')]);
  }
  return rows.map((r) => r.map(cell).join(',')).join('\r\n');
}
