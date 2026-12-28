# CLAUDE.md

Guidance for Claude Code in this repo.

## Why we are building this

Mandu Check is the Track 3 entry for the **Patram Innovision Hackathon by BharatGen**.
*Mandu* means medicine in Telugu.

**Problem.** A wrong dose read from a prescription is worse than no reading at all. A document
model that reads most lines correctly is still unsafe if nobody can tell which lines are wrong.
The prescriptions we target carry handwriting, clinic stamps, smudges, struck-through lines,
sound-alike medicine names, and food instructions in Hindi or Telugu.

**Goal: zero silent errors.** A *silent error* is a wrong line that the system auto-accepted.
Mandu Check sits on top of BharatGen's Patram 1.5 and auto-accepts a medicine line only when it
can show the reading is right. Every other line goes to a pharmacist, with a reason readable in a
second.

**Priority when goals conflict:** silent errors first, coverage second. Never trade a new silent
error for more coverage. Abstaining is a correct answer.

## Rules that must not break

- A function in `mandu_check/normalize.py` returns `None` when text cannot be read with
  confidence. `None` sends the line to a pharmacist. It never means "guess".
- Synthetic or permitted documents only. No real patient or medical record. Every generated page
  says `SYNTHETIC SAMPLE`.
- Choose thresholds on the calibration split only. Freeze them in `config/thresholds.json`.
  Score the test split once. Do not tune anything after looking at test results.
- Mock numbers test the code, never Patram's accuracy. Never report them as results.
- `eval.py` stays standard library only, so judges can re-score cached outputs without a GPU.
- Not a medical device. A pharmacist stays in the loop for every line not auto-accepted.

## Pipeline

```
image -> Patram pass 1 (whole page to JSON)
      -> rules (known medicine, usual strength, dose pattern, duration, food note)
      -> Patram pass 2 (re-ask strength, frequency, duration, crossed-out per line)
      -> accept / review (with reasons; crossed-out lines too, only the raw level drops)
```

Pass 2 runs only for lines that could still be accepted. Both passes must agree, and pass 2 must
be confident.

Three levels are scored on the same cached outputs:

| level | trusts |
|---|---|
| raw | Patram as-is, but respects its null, unclear and crossed-out answers |
| rules | raw plus medicine dictionary, strengths, dose grammar, duration and food-note parsing |
| full | rules plus the second Patram pass with agreement and confidence checks |

## Files

| path | what |
|---|---|
| `mandu_check/generate.py` | synthetic prescriptions and ground truth |
| `mandu_check/patram_run.py` | Patram pass 1 and 2, prompts, cached to `outputs/` (resumable) |
| `mandu_check/parse.py` | parses Patram's answers |
| `mandu_check/normalize.py` | dose, duration, strength, food notes (English, Hindi, Telugu) |
| `mandu_check/checker.py` | accept / review / drop decision and thresholds |
| `mandu_check/lab.py` | lab reports: pages, prompts, checks, run and score (`python -m mandu_check.lab score`). Test pages are scored: tune nothing on them |
| `mandu_check/summary.py` | doctor's summary, age care, optional Gemini wording that cannot write a dose |
| `mandu_check/run_one.py` | check any new page end to end (GPU) |
| `mandu_check/mock.py` | simulated Patram outputs, made-up error rates |
| `mandu_check/backends.py`, `mandu_check/pipeline.py` | swappable model backends and the checks behind the API |
| `api/app.py`, `api/static/index.html` | API service and demo website (contract in `docs/API.md`) |
| `tests/test_api.py` | site decisions must equal `eval.py` scoring |
| `eval.py` | all scoring, calibration, bootstrap intervals |
| `config/medicines.json` | generic names with usual strengths |
| `data/synth/` | 150 pages: 30 dev, 45 calibration, 75 test |
| `data/handwriting_kit/` | 12 prescriptions to hand-copy and photograph, with ground truth |
| `notebooks/run_patram_kaggle.ipynb` | GPU run on Kaggle |

## Commands

```bash
python tests/test_normalize.py                        # unit tests
python tests/test_api.py                              # needs requirements-api.txt
python -m uvicorn api.app:app --port 8000             # demo website
python -m mandu_check.mock                            # simulated outputs
python eval.py --mock --calibrate                     # pipeline check, no GPU
python eval.py                                        # score real cached outputs
```

Real Patram run (GPU, e.g. Kaggle T4 x2; `HF_TOKEN` with access to `bharatgenai/Patram1.5-7B`):

```bash
pip install transformers==4.57.6 accelerate torch
python -m mandu_check.patram_run --pass 1
python -m mandu_check.patram_run --pass 2
python eval.py --calibrate --split calibration
python eval.py --split test
```

Laptop needs only `requirements.txt` (Pillow, NumPy). Never commit `HF_TOKEN` or `.env`.

## Current status (2026-12-28)

- Unit tests, API tests and mock pipeline pass on Windows, Python 3.13.
- Real Patram outputs for all 150 pages are in `outputs/`. Thresholds are frozen in
  `config/thresholds.json`. The test split has been scored: do not tune anything on it.
- Test result: raw 39 silent errors in 245 accepted lines, full 0 in 193 at 82.8% coverage. Details
  and failures are in the README "Results" section.
- Lab reports (40 synthetic pages, scored once): full 0 silent errors in 212 rows, raw Patram 1 in 263.
- Handwriting kit photos (`data/handwriting_kit/images/`) not collected yet.

## Watch out

- Without `config/thresholds.json`, the checker silently uses defaults in `checker.Thresholds`.
- When no errors are observed, the bootstrap interval reads "0.0% to 0.0%". That does not prove a
  zero error rate. Report the accepted-line count with it.
- Synthetic pages are cleaner than real ones. The medicine list covers only tablets and capsules.
- On Windows, set `PYTHONUTF8=1`: `run_one --json` writes Hindi and Telugu text without
  `encoding="utf-8"`.
