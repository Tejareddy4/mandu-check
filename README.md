# Mandu Check

**Zero silent errors for prescription reading with Patram 1.5.**
Track 3 entry for the Patram Innovision Hackathon by BharatGen.

*Mandu* means medicine in Telugu.

A wrong dose read from a prescription is worse than no reading at all. Mandu Check sits on top of
BharatGen's Patram 1.5 document model and auto-accepts a medicine line only when it can show the
reading is right. Every other line goes to a pharmacist, with a reason they can read in a second.

> All prescriptions in this repo are synthetic. Names, clinics and registration numbers are invented,
> and every page says "SYNTHETIC SAMPLE". No real patient or medical record was used.

## How it works

```
prescription image
      │
      ▼
Patram pass 1 ── whole page to JSON (copy as written, null if blank, flag unclear, flag crossed out)
      │
      ▼
Rules ── known medicine? usual strength for it? dose pattern (1-0-1, BD, TDS, OD, HS)?
      │   duration readable? food note readable (English, Hindi or Telugu)?
      ▼
Patram pass 2 ── re-ask strength, dose pattern, duration and "crossed out?" for that line alone
      │   (only for lines the rules haven't already sent to review)
      │   both passes must agree, and pass 2 must be confident
      ▼
accept  /  review (with reasons; crossed-out lines go here too)
```

Three levels are scored on the same cached Patram outputs:

| level | what it trusts |
|---|---|
| raw | Patram as-is, but respects its own abstention (null, unclear, crossed out) |
| rules | raw + medicine dictionary, allowed strengths, dose-pattern grammar, duration and food-note parsing |
| full | rules + second Patram pass with agreement and confidence checks |

## The test set

`python -m mandu_check.generate` makes 150 prescriptions with exact ground truth,
split 30 dev / 45 calibration / 75 test by a fixed seed. Hard cases are tagged:

| tag | what it is |
|---|---|
| handwritten | handwriting-style fonts for the doctor's writing |
| tilted, low_quality, stamp | rotation, blur, noise, JPEG artefacts, a clinic seal over the text |
| smudged | an ink blot over the strength, so it cannot be read; the right answer is to abstain |
| blank_field | duration left empty; the right answer is null, not a guess |
| crossed_out | a struck-through line that must not be dispensed |
| look_alike | sound-alike medicines on one page (Hydroxyzine / Hydralazine, Metformin / Metoprolol) |
| indic_note | food instructions in Hindi or Telugu, e.g. "खाने के बाद", "భోజనం తర్వాత" |

**Metrics.** *Silent error rate*: wrong lines among auto-accepted lines (a crossed-out, smudged,
blank or invented line counts as wrong if accepted). *Coverage*: correctly auto-accepted lines out of
lines a perfect reader could accept. *Wrongly dropped*: real medicines left out because Patram called
them crossed out. Only the raw level drops lines; Mandu Check asks a pharmacist to confirm. Thresholds are chosen on the calibration split only, frozen in
`config/thresholds.json`, and the test split is scored once. Every number comes with a 95% interval
from 2,000 page-level bootstrap resamples, so a small test set can't hide behind a single figure.

**Real handwriting.** Synthetic fonts are not real handwriting, so `data/handwriting_kit/kit.md` lists
12 made-up prescriptions for a person to copy by hand and photograph. Their ground truth is known in
advance, so the photos are scored with the same `eval.py`.

## Reproduce

Score the cached Patram outputs (no GPU, standard library only):

```bash
python eval.py                 # test split
python eval.py --split all
```

Re-run Patram itself on a GPU (Kaggle "GPU T4 x2" works in float16):
open `notebooks/run_patram_kaggle.ipynb`, or

```bash
pip install transformers==4.57.6 accelerate torch
export HF_TOKEN=...            # token with access to bharatgenai/Patram1.5-7B
python -m mandu_check.patram_run --pass 1
python -m mandu_check.patram_run --pass 2
python eval.py --calibrate --split calibration
python eval.py --split test
```

Check your own page (synthetic or permitted documents only), with reasons for every line:

```bash
python -m mandu_check.run_one my_page.jpg
```

Score the handwriting photos:

```bash
python -m mandu_check.patram_run --pass 1 --data data/handwriting_kit --out outputs/handwriting
python -m mandu_check.patram_run --pass 2 --data data/handwriting_kit --out outputs/handwriting
python eval.py --data data/handwriting_kit --outputs outputs/handwriting --split test
```

Unit tests: `python tests/test_normalize.py`, and `node tests/test_site.mjs` for the console's review rules

Pipeline check without a GPU (simulated outputs, **not** Patram's accuracy):

```bash
python -m mandu_check.mock
python eval.py --mock --calibrate
```

## API service and demo website

Mandu Check also runs as a document-checking service that any app can call. Upload an image to
`POST /v1/check` and get every line back as accept or review, with reasons. A demo website at
`/` uses the same endpoints. The model is a setting: Patram 1.5 locally, any OpenAI-compatible
vision endpoint, or cached outputs for a no-GPU laptop demo.

```bash
pip install -r requirements-api.txt
MANDU_BACKEND=cached uvicorn api.app:app --reload     # then open http://localhost:8000
```

Setup, endpoints, API keys and Docker: [docs/API.md](docs/API.md).

## Results

Real Patram 1.5 outputs, test split, scored once with frozen thresholds: 75 pages, 271 medicine lines,
233 of which a perfect reader could accept.

| level | auto-accepted | silent errors | silent error rate (95% CI) | coverage (95% CI) | to review | medicines wrongly dropped |
|---|---|---|---|---|---|---|
| raw Patram | 245 | **39** | 15.9% (11.3% to 21.1%) | 88.4% (83.4% to 92.8%) | 2 | 15 |
| + rules | 206 | **0** | 0.0% | 88.4% (83.4% to 92.8%) | 65 | 0 |
| full Mandu Check | 193 | **0** | 0.0% | 82.8% (76.7% to 88.1%) | 78 | 0 |

Zero errors seen is not proof of a zero error rate. With 0 errors in 193 accepted lines, the true rate
could still be up to about 1.5% (one-sided 95% bound, treating lines as independent).

**What Patram did well.** On matched lines it read every medicine name, dose pattern, duration and
readable strength correctly. It abstained on all 17 smudged strengths, returned null for all 12 blank
durations and flagged all 9 crossed-out lines.

**Where the 39 raw errors came from**

- 27 misread food notes, nearly all Telugu. On `rx_007`, "భోజనం తర్వాత" (after food) came back as
  "బ్రోజిన్ తర్వాత", which is not a word. A few Hindi notes came back in Telugu script (`rx_111`).
- 12 lines with a blank duration. Patram correctly returned null, but trusting the line as it stands
  means nobody notices that the duration is missing.

**By language of the food note**

| note on the page | lines | raw Patram: wrong / accepted | Mandu Check: wrong / accepted | to review |
|---|---|---|---|---|
| Telugu | 29 | 25 / 25 | 0 / 0 | 29 |
| Hindi | 23 | 3 / 22 | 0 / 17 | 6 |
| English | 149 | 9 / 135 | 0 / 119 | 30 |
| none | 70 | 2 / 63 | 0 / 57 | 13 |

Telugu lines all went to a pharmacist: safe, but not automated yet. This split was added after scoring, only
to report the same outputs. No threshold or rule changed.

**Other failures we found**

- Patram called 15 smudged lines "crossed out" (for example Atorvastatin on `rx_007`). Trusting that
  flag would silently lose a real medicine, so Mandu Check sends these lines to a pharmacist.
- The second pass caught no extra errors on this test set. The rules had already stopped all 39, and
  pass 2 sent 13 correct lines to review, mostly because its answer included the neighbouring field
  ("TDS 7d" for "7d"). We keep it as a safety net for misread strengths and doses, which these pages
  did not produce.

**Lab reports (second document type)**

Real Patram 1.5 outputs on 40 synthetic printed lab reports, scored once, with no threshold tuned for them:
263 readable rows and 19 rows smudged or blank on purpose.

| level | auto-accepted | silent errors | readable rows accepted correctly |
|---|---|---|---|
| raw Patram | 263 | 1 | 99.6% |
| + rules | 234 | **0** | 89.0% |
| full Mandu Check | 212 | **0** | 80.6% |

- Patram read every readable number correctly. Its one error was a unit, "/cummm" for "/cumm" on `lab_017`.
  On these clean pages the checks cost coverage and prevent little. With 0 errors in 212 rows, the true
  rate could still be up to about 1.4%.
- When H or L is printed right after a result, Patram often returns "232 H" as the number. The checks send those
  rows to a person. We saw this while scoring, so we left the rule alone.
- Our first raw count was 24, because the scorer marked "232 H" as wrong (22 rows) and did not know Patram's
  own "illegible" tag (1 row). We corrected that in Patram's favour. The checked levels did not change.
- "Above" or "below" comes only from the range printed on the report. Mandu Check has no medical ranges of its own.

Re-score without a GPU: `python -m mandu_check.lab score`.

While checking the dev and calibration pages, before scoring the test split, we fixed a bug in our own
food-note parser: it rejected "(A/F)" and "(B/F)" because of the brackets.

## Files

| path | what |
|---|---|
| `mandu_check/generate.py` | synthetic prescriptions and ground truth |
| `mandu_check/patram_run.py` | Patram pass 1 and pass 2, cached to `outputs/` |
| `mandu_check/checker.py` | accept / review with reasons (raw level can also drop) |
| `mandu_check/normalize.py` | dose patterns, durations, strengths, food notes in English, Hindi, Telugu |
| `mandu_check/run_one.py` | check any new page end to end |
| `eval.py` | one script that scores everything, with bootstrap intervals |
| `data/handwriting_kit/` | sheet to copy by hand, plus its ground truth |
| `api/app.py` | API service |
| `api/static/` | website (`index.html`) and review console (`app.html`), plain HTML, CSS and JavaScript with no build step |
| `mandu_check/backends.py`, `mandu_check/pipeline.py` | swappable model backends and the checks behind the API |
| `mandu_check/summary.py` | one summary for the doctor from several checked pages; optional Gemini wording that cannot write a dose |
| `mandu_check/lab.py`, `data/lab/`, `outputs/lab.jsonl` | lab report pages, checks, saved Patram answers and score |
| `config/medicines.json` | medicine names and usual strengths used by the generator and checker |

## Limits

- Synthetic pages are cleaner than many real ones. Real handwriting will be harder.
- The medicine list is small (32 generics) and only covers tablets and capsules.
- Lab reports: 22 common tests, clean printed pages only. Discharge summaries and scans are not checked at all.
- Confidence comes from token probabilities, which are a rough signal.
- Not a medical device. A pharmacist stays in the loop for every line that is not auto-accepted.

## License

MIT. Fonts are under their own licenses (see `fonts/README.md`).
