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
      │   both passes must agree, and pass 2 must be confident
      ▼
accept  /  review (with reasons)  /  drop (crossed out)
```

Three levels are scored on the same cached Patram outputs:

| level | what it trusts |
|---|---|
| raw | Patram as-is, but respects its own abstention (null, unclear, crossed out) |
| rules | raw + medicine dictionary, allowed strengths, dose-pattern grammar, duration and food-note parsing |
| full | rules + second Patram pass with agreement and confidence checks |

## The test set

`python -m mandu_check.generate` makes 100 prescriptions (344 medicine lines) with exact ground truth,
split 20 dev / 30 calibration / 50 test by a fixed seed. Hard cases are tagged:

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
lines a perfect reader could accept. Thresholds are chosen on the calibration split only, frozen in
`config/thresholds.json`, and the test split is scored once.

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

Pipeline check without a GPU (simulated outputs, **not** Patram's accuracy):

```bash
python -m mandu_check.mock
python eval.py --mock --calibrate
```

## Results

_Filled in after the Kaggle run._

## Files

| path | what |
|---|---|
| `mandu_check/generate.py` | synthetic prescriptions and ground truth |
| `mandu_check/patram_run.py` | Patram pass 1 and pass 2, cached to `outputs/` |
| `mandu_check/checker.py` | accept / review / drop with reasons |
| `mandu_check/normalize.py` | dose patterns, durations, strengths, food notes in English, Hindi, Telugu |
| `eval.py` | one script that scores everything |
| `config/medicines.json` | medicine names and usual strengths used by the generator and checker |

## Limits

- Synthetic pages are cleaner than many real ones. Real handwriting will be harder.
- The medicine list is small (32 generics) and only covers tablets and capsules.
- Confidence comes from token probabilities, which are a rough signal.
- Not a medical device. A pharmacist stays in the loop for every line that is not auto-accepted.

## License

MIT. Fonts are under their own licenses (see `fonts/README.md`).
