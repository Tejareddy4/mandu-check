// Checks the review rules behind the console. Run with `node tests/test_site.mjs`.
import assert from 'node:assert/strict';
import { category, docState, flagged, lineState, modelWrong, prefill, stats, toCsv, validate } from '../api/static/logic.js';

const line = (o = {}) => ({
  line: 1, decision: 'review', raw_decision: 'accept', reasons: [],
  medicine: { name: 'Paracetamol', strength: '650', unit: 'mg', frequency: '1-0-1', duration_days: 5, food_timing: 'after_food' },
  as_read: { name: 'Paracetamol', strength: '650' }, ...o,
});
const meds = { Paracetamol: { unit: 'mg', strengths: ['500', '650'] } };
const good = { name: 'Paracetamol', strength: '650', unit: 'mg', frequency: '1-0-1', duration_days: '5', timing: 'after_food' };

// A field in doubt never starts filled in.
const doubted = line({ reasons: ["strength read differently twice ('650 mg' vs '500 mg')", 'second reading has low confidence: frequency 0.65'] });
assert.deepEqual([...flagged(doubted)].sort(), ['frequency', 'strength']);
assert.equal(prefill(doubted).strength, '');
assert.equal(prefill(doubted).duration_days, 5);
assert.deepEqual([...flagged(line({ reasons: ['the reader marked unclear: strength', 'strength missing'] }))], ['strength']);
assert.ok(flagged(line({ reasons: ["name 'Paracetmol' is not a known medicine"] })).has('name'));

// Nothing incomplete can be confirmed; an unusual strength needs a second press.
assert.deepEqual(validate(good, meds), { errors: {}, warnings: [] });
for (const k of Object.keys(good)) assert.ok(validate({ ...good, [k]: '' }, meds).errors[k], k);
assert.equal(validate({ ...good, strength: '5000' }, meds).warnings.length, 1);
assert.equal(validate({ ...good, name: 'Paracetmol' }, meds).warnings.length, 1);

// States: only an accepted or decided line stops being pending.
const doc = (l, resolutions = {}) => ({ name: 'a', result: { lines: [l] }, resolutions });
assert.equal(lineState(doc(line()), line()), 'pending');
assert.equal(docState(doc(line({ decision: 'accept' }))), 'ready');
assert.equal(docState(doc(line({ decision: 'accept' }), { 1: { action: 'reopened' } })), 'review');
assert.equal(docState(doc(line(), { 1: { action: 'waiting' } })), 'waiting');
assert.equal(docState({ result: { lines: [] } }), 'unreadable');

// Losing a real medicine counts against the model; leaving out a crossed-out line does not.
assert.ok(modelWrong(line({ raw_decision: 'drop', truth: { correct: false, error: 'smudged field' } })));
assert.ok(!modelWrong(line({ raw_decision: 'drop', truth: { correct: false, error: 'crossed out' } })));
assert.equal(stats([doc(line({ decision: 'accept', truth: { correct: false, error: 'timing' } }))]).slipped, 1);

assert.equal(category("food instruction 'x' not understood"), 'Food note not understood');
assert.equal(category('duration missing or not understood'), 'Duration missing');
assert.match(toCsv([{ ...doc(line()), name: '=cmd()' }]), /\r\n'=cmd\(\),1,pending/);
console.log('ok test_site');
