# Mandu Check API

Document checking as a service. A client uploads a document image. The service reads it with a
vision model and checks every line. Each line comes back as `accept`, `review` (with reasons) or
`drop` (kept for compatibility, always 0: a crossed-out line now comes back as `review`). Any app can call it over HTTP. The demo website at `/` uses the same endpoints.

The model is a setting, not part of the API. The default is BharatGen's Patram 1.5. Any
OpenAI-compatible vision endpoint also works.

## Run it on your machine

Windows PowerShell:

```powershell
git clone https://github.com/Tejareddy4/mandu-check
cd mandu-check
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-api.txt
$env:MANDU_BACKEND = "cached"
uvicorn api.app:app --reload --port 8000
```

macOS or Linux:

```bash
pip install -r requirements-api.txt
MANDU_BACKEND=cached uvicorn api.app:app --reload --port 8000
```

Then open http://localhost:8000 for the site, http://localhost:8000/app.html for the console and http://localhost:8000/docs for interactive
API docs.

`cached` needs no GPU. It answers only for the bundled synthetic sample pages, from cached model
outputs. These are the real Patram outputs once `outputs/pass1.jsonl` exists, and the simulated
outputs before that (the site says which). To read new documents, pick a model backend.

## Backends

| `MANDU_BACKEND` | What it needs | Settings |
|---|---|---|
| `cached` | nothing | none |
| `playground` | a key from playground.bharatgen.com/vision/keys (BharatGen's hosted Patram 1.5, uses credits) | `PATRAM_API_KEY`; optional `MANDU_OPENAI_BASE_URL` and `MANDU_OPENAI_MODEL` if the Code example on the playground shows a different host or model name |
| `openai` | any OpenAI-compatible chat endpoint that takes images | `MANDU_OPENAI_BASE_URL` (default `http://localhost:8001/v1`, so the model server and this API don't share port 8000), `MANDU_OPENAI_MODEL`, `MANDU_OPENAI_API_KEY` (leave empty for a local server), `MANDU_OPENAI_LOGPROBS=1` |
| `patram` | a 16 GB+ GPU, `torch`, `transformers==4.57.6`, `accelerate`, and `HF_TOKEN` with access to the gated Patram repo | `PATRAM_MODEL` |

Serving Patram for the `openai` backend: run it with vLLM using the launch script on the Patram
model card, then point `MANDU_OPENAI_BASE_URL` at it. Confidence checks use token log-probabilities.
If a server doesn't return them, the response says `"confidence_checks": false`, and the
agreement and rule checks still apply.

Run the hackathon passes through the hosted API instead of a GPU:

```powershell
$env:PATRAM_API_KEY = "<your key>"
python -m mandu_check.patram_run --backend playground --pass 1 --limit 3 --out outputs/playground_test
```

## Service settings

| Variable | Meaning | Default |
|---|---|---|
| `MANDU_API_KEYS` | comma-separated keys clients send in `X-API-Key`. Empty means no auth, for local use only | empty |
| `MANDU_MAX_MB` | largest upload in MB | 10 |
| `MANDU_CORS_ORIGINS` | comma-separated browser origins allowed to call the API from another site | none |

Set `MANDU_API_KEYS` before you put the service on the internet.

## Endpoints

| Method and path | What it does |
|---|---|
| `POST /v1/check?profile=prescription` | Read and check a page. Form field `file` (JPEG, PNG or WebP). |
| `POST /v1/read` | Read any document as Markdown, or extract what the optional form field `prompt` asks for. No checks. |
| `POST /v1/check?profile=lab_report` | Read and check a lab report. Each row comes back with `as_read`, `decision`, `reasons` and `status` (above, below or within the range printed on the page). |
| `POST /v1/summary` | One doctor's summary from several `/v1/check` results of the same patient. Lab reports go in `labs`, their proven rows come back in `lab_results`. Unproven lines are listed as open, never as medicines. |
| `GET /v1/profiles` | Document types that have checks. |
| `GET /v1/rules` | The known medicines and the thresholds a line is checked against. |
| `GET /v1/health` | Status, backend, model and whether a key is needed. |
| `GET /v1/samples` | Synthetic sample pages for trying the API. |
| `GET /v1/results` | Scores of the real Patram run (`outputs/results_test.json`), or `{"available": false}`. Never simulated numbers. |

Each line also carries `raw_decision`: what the model alone would do, with no checks. For the bundled
sample pages in `cached` mode, `truth` says whether the reading is right, scored as in `eval.py`.

### Example

```bash
curl -X POST "http://localhost:8000/v1/check?profile=prescription" \
  -H "X-API-Key: YOUR_KEY" \
  -F "file=@prescription.jpg"
```

Response, shortened:

```json
{
  "profile": "prescription",
  "summary": {"accept": 1, "review": 1, "drop": 0, "lines": 2, "status": "needs_review"},
  "lines": [
    {"line": 1, "decision": "accept", "reasons": [],
     "medicine": {"name": "Paracetamol", "strength": "650", "unit": "mg", "frequency": "1-0-1",
                  "duration_days": 5, "food_timing": "after_food"}},
    {"line": 2, "decision": "review", "reasons": ["the reader marked unclear: strength", "strength missing"],
     "medicine": {"name": "Amoxicillin", "strength": null, "unit": null, "frequency": "1-0-0",
                  "duration_days": 10, "food_timing": "after_food"}}
  ],
  "confidence_checks": true,
  "backend": {"backend": "openai", "model": "bharatgenai/Patram1.5-7B"},
  "disclaimer": "Decision support only. A pharmacist checks every line that is not auto-accepted."
}
```

A standard-library Python client is in `clients/python_client.py`.

## Adding a document type

A profile is a set of prompts plus a checker. `prescription` is the first, `lab_report` the second. To add one (for example
a pharmacy bill or a lab report), add its prompts and checks beside `mandu_check/checker.py`,
register it in `PROFILES` in `mandu_check/pipeline.py`, and route it in `api/app.py`. The API shape
stays the same.

## Docker

```bash
docker build -t mandu-check .
docker run -p 8000:8000 -e MANDU_BACKEND=cached mandu-check
```

## Limits

- Use only synthetic or permitted documents. Never real Aadhaar, PAN, bank or medical records in a demo.
- Decision support, not a medical device.
- Requests are handled one model call at a time per process. Run more workers behind a queue for heavy traffic.

## Doctor's summary from earlier prescriptions

A clinic system can use the service as a third party: a patient brings old prescriptions, and the
doctor gets one list before the consultation.

1. Send each page to `POST /v1/check`.
2. Send the results together to `POST /v1/summary`, adding a `name` to each page:

```json
{"pages": [{"name": "2026-03 clinic A", "lines": [ ...lines from /v1/check... ]}]}
```

For a line a person has decided, set `decision` to `confirmed` (with the corrected `medicine`) or
`left_out`. Add `age` (years) when you know it: under 18, no line is accepted without a person, and
from 65 the summary asks for extra care. Age never lets a line through. The answer has `medicines` (proven lines, with `differs` when pages disagree), `open`
(lines nobody has proven), `unread_pages`, `complete` and `ai`.

Patram does all the reading. Gemini is optional and only arranges the result into sentences. Set
`GEMINI_API_KEY` to turn it on. It receives medicine names only: no image, patient detail or dose.
It must answer with placeholders such as `{M1}`, which the service replaces with the checked text.
An answer that writes a number or a medicine name, or leaves one out, is thrown away and the facts
are returned without it. `MANDU_GEMINI_MODEL` and `MANDU_GEMINI_DAILY` set the model and a daily limit.
