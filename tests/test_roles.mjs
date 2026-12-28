// Checks the role explanations. Run with `node tests/test_roles.mjs`.
import assert from 'node:assert/strict';
import { ROLES, dose, explain, quantity, questions } from '../api/static/roles.js';

const meds = { Metronidazole: { unit: 'mg', strengths: ['200', '400'], forms: ['Tab'] } };
const line = (o = {}) => ({
  line: 1, decision: 'accept', raw_decision: 'accept', reasons: [], second_reading: {},
  medicine: { name: 'Metronidazole', strength: '400', unit: 'mg', frequency: '1-0-1', duration_days: 5, food_timing: 'after_food' },
  as_read: { name: 'Metronidazole', strength: 400, unit: 'mg', frequency: '1-0-1', duration: '5d', timing: '(A/F)' }, ...o,
});
const doc = (l, resolutions = {}) => ({ created: 0, resolutions, result: { lines: [l], document_sha256: 'abc' } });
const show = (role, d) => explain(role, d, meds);

// Dose words and counts. A count that isn't fixed by the page is never made up.
assert.deepEqual(dose('1-0-1'), { text: '1 in the morning, 1 at night', perDay: 2 });
assert.equal(dose('1-1-1-1').perDay, 4);
assert.equal(dose('sometimes'), null);
assert.equal(dose('0-0-0'), null);
const v = { name: 'Metronidazole', strength: '400', unit: 'mg', frequency: '1-0-1', duration_days: 5 };
assert.equal(quantity(v, meds), '10 tablets');
for (const o of [{ frequency: 'SOS' }, { duration_days: '' }, { name: 'Unknown syrup' }, { unit: 'ml' }, { strength: '4000' }]) assert.equal(quantity({ ...v, ...o }, meds), null);

// A patient never sees a value from a line that is still open, waiting or left out.
const open = line({ decision: 'review', reasons: ["food instruction 'x' not understood"] });
for (const d of [doc(open), doc(open, { 1: { action: 'waiting' } }), doc(open, { 1: { action: 'left_out' } }), doc(line(), { 1: { action: 'reopened' } })]) {
  assert.doesNotMatch(JSON.stringify(show('patient', d).cards), /Metronidazole|400|morning|5 days/);
}
assert.match(show('patient', doc(open)).alert, /1 of 1 line still needs a person/);
assert.match(JSON.stringify(show('patient', doc(line())).cards), /Metronidazole 400 mg.*1 in the morning, 1 at night.*10 tablets/);

// The shop is told not to give an open line, and what to find out.
assert.equal(show('shop', doc(open)).cards[0].status[2], 'Do not give yet');
assert.deepEqual(questions(open), ['Before or after food?']);
assert.deepEqual(questions(line({ reasons: ['no second reading'] })), ['Is this whole line right?']);
assert.match(questions(line({ reasons: ['the reader says this line is crossed out'] }))[0], /cancelled/);
// A smudge read as crossed out still has its missing strength asked for.
const smudged = line({ reasons: ['the reader says this line is crossed out'], medicine: { ...line().medicine, strength: null, unit: null } });
assert.deepEqual(questions(smudged), ['Is this line cancelled, or only smudged?', 'What strength?']);

// A person's correction wins over the reading, and the auditor sees who made it.
const fixed = doc(open, { 1: { action: 'confirmed', by: 'Asha', at: '2026-12-28', values: { ...v, strength: '200', timing: 'before_food' } } });
assert.match(JSON.stringify(show('shop', fixed).cards), /Metronidazole 200 mg/);
assert.match(JSON.stringify(show('auditor', fixed).cards), /Asha/);

for (const r of Object.keys(ROLES)) assert.ok(show(r, { created: 0, result: { lines: [] } }).alert);
console.log('ok test_roles');
