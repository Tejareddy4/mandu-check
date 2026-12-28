"""Mandu Check API: document checking as a service, plus the demo website.

    pip install -r requirements-api.txt
    MANDU_BACKEND=cached uvicorn api.app:app --reload        # laptop demo, no GPU
    open http://localhost:8000          (demo site)   http://localhost:8000/docs   (API docs)

Settings (environment variables):
    MANDU_BACKEND         cached | patram | openai                     (default cached)
    MANDU_API_KEYS        comma-separated keys clients send as X-API-Key; empty = no auth (local only)
    MANDU_MAX_MB          largest upload in MB                          (default 10)
    MANDU_CORS_ORIGINS    comma-separated origins allowed to call from a browser (default none)
    GEMINI_API_KEY        turns on AI wording in /v1/summary; empty = facts only
    MANDU_GEMINI_MODEL    (default gemini-3.5-flash-lite)     MANDU_GEMINI_DAILY   calls a day (default 200)
    plus the backend settings in mandu_check/backends.py
"""
from __future__ import annotations

import io
import json
import os
import secrets
import sys
import threading
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import eval as scoring  # noqa: E402  (the repo's eval.py)
from mandu_check import lab  # noqa: E402
from mandu_check.backends import make_backend  # noqa: E402
from mandu_check.checker import MEDS, Thresholds  # noqa: E402
from mandu_check.pipeline import PROFILES, check_lab, check_prescription, read_document  # noqa: E402
from mandu_check.summary import Gemini, summarise  # noqa: E402

VERSION = "0.1.0"
MAX_BYTES = int(float(os.getenv("MANDU_MAX_MB", "10")) * 1024 * 1024)
API_KEYS = {k.strip() for k in os.getenv("MANDU_API_KEYS", "").split(",") if k.strip()}
ALLOWED_TYPES = {"image/jpeg", "image/png", "image/webp"}
# Shown first on the demo site. Labels describe the page, not how well it was read.
DEMO_PAGES = {"rx_129": "Clean print", "rx_120": "Handwritten", "rx_119": "Smudged"}

app = FastAPI(
    title="Mandu Check API",
    version=VERSION,
    description="Upload a document image and get back what was read, with every line marked accept, "
                "review or drop and the reasons. Built on BharatGen's Patram 1.5 by default; the model is a "
                "setting. Use only synthetic or permitted documents.",
)
origins = [o.strip() for o in os.getenv("MANDU_CORS_ORIGINS", "").split(",") if o.strip()]
if origins:
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"],
                       allow_headers=["X-API-Key", "Content-Type"])

_backend = None
_lock = threading.Lock()


def backend():
    global _backend
    with _lock:
        if _backend is None:
            _backend = make_backend()
        return _backend


def require_key(x_api_key: str | None = Header(default=None)):
    if not API_KEYS:
        return None
    if not x_api_key or not any(secrets.compare_digest(x_api_key, k) for k in API_KEYS):
        raise HTTPException(status_code=401, detail="Missing or wrong X-API-Key header.")
    return x_api_key


async def load_image(file: UploadFile):
    from PIL import Image, UnidentifiedImageError

    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(415, f"Send a JPEG, PNG or WebP image, not {file.content_type}.")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, f"Image is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError):
        raise HTTPException(400, "The file could not be opened as an image.")
    if img.width * img.height > 40_000_000:
        raise HTTPException(413, "Image has too many pixels.")
    return img.convert("RGB"), data


def thresholds():
    b = backend()
    if b.name == "cached" and getattr(b, "source", "") == "mock":
        return Thresholds.load(ROOT / "config" / "thresholds_mock.json")
    return Thresholds.load(ROOT / "config" / "thresholds.json")


@lru_cache(maxsize=1)
def ground_truth() -> dict:
    p = ROOT / "data" / "synth" / "ground_truth.jsonl"
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []
    return {r["id"]: r for r in rows}


def add_truth(res: dict) -> dict:
    """Bundled sample pages have known answers: say whether each reading is right, scored as in eval.py."""
    case = ground_truth().get(res["page_id"])
    if case:
        pairs = scoring.match(case["medicines"], [x["as_read"] for x in res["lines"]])
        for k, x in enumerate(res["lines"]):
            g = case["medicines"][pairs[k]] if k in pairs else None
            error = scoring.line_error(g, {**x["medicine"], "timing": x["medicine"]["food_timing"]})
            x["truth"] = {"correct": not error, "error": error,
                          "expected": {f: scoring.gt_values(g)[f] for f in error.split(",") if f in scoring.FIELDS}}
    return res


@app.get("/v1/health", tags=["service"])
def health():
    b = backend()
    return {"status": "ok", "version": VERSION, "auth": "api_key" if API_KEYS else "off", **b.describe()}


@app.get("/v1/profiles", tags=["service"])
def profiles():
    return {"profiles": PROFILES, "read": "POST /v1/read reads any document as Markdown, with no checks."}


@app.get("/v1/rules", tags=["service"])
def rules():
    """What a line is checked against: the known medicines and the frozen thresholds."""
    return {"medicines": MEDS, "thresholds": thresholds().to_dict()}


@app.post("/v1/check", tags=["documents"])
async def check(file: UploadFile = File(..., description="Document image (JPEG, PNG or WebP)"),
                profile: str = Query("prescription", description="Document profile"),
                _key=Depends(require_key)):
    """Read a document and check every line. Lines come back as accept, review (with reasons) or drop."""
    if profile not in PROFILES:
        raise HTTPException(404, f"Unknown profile '{profile}'. See GET /v1/profiles.")
    img, data = await load_image(file)
    try:
        from starlette.concurrency import run_in_threadpool
        if profile == "lab_report":
            return await run_in_threadpool(check_lab, backend(), img, data)
        return add_truth(await run_in_threadpool(check_prescription, backend(), img, data, thresholds()))
    except LookupError as e:
        raise HTTPException(422, str(e))
    except OSError as e:
        raise HTTPException(502, f"The model backend did not answer: {e}")


@app.post("/v1/read", tags=["documents"])
async def read(file: UploadFile = File(...),
               prompt: str | None = Form(None, description="What to extract. Empty = whole page as Markdown."),
               _key=Depends(require_key)):
    """Promptable OCR for any document: handwritten notes, forms, bills. No checks are applied."""
    img, data = await load_image(file)
    if prompt and len(prompt) > 2000:
        raise HTTPException(400, "Prompt is longer than 2,000 characters.")
    try:
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(read_document, backend(), img, data, prompt)
    except LookupError as e:
        raise HTTPException(422, str(e))
    except OSError as e:
        raise HTTPException(502, f"The model backend did not answer: {e}")


class SummaryMedicine(BaseModel):
    name: str | None = Field(None, max_length=120)
    strength: str | None = Field(None, max_length=20)
    unit: str | None = Field(None, max_length=10)
    frequency: str | None = Field(None, max_length=20)
    duration_days: int | None = Field(None, ge=1, le=365)
    food_timing: str | None = Field(None, max_length=20)


class SummaryLine(BaseModel):
    line: int
    decision: Literal["accept", "confirmed", "review", "waiting", "left_out", "drop"]
    medicine: SummaryMedicine
    reasons: list[str] = Field(default_factory=list, max_length=20)


class SummaryPage(BaseModel):
    name: str = Field(max_length=200)
    lines: list[SummaryLine] = Field(max_length=40)


class LabAsRead(BaseModel):
    test: str | None = Field(None, max_length=100)
    result: str | None = Field(None, max_length=100)
    unit: str | None = Field(None, max_length=100)
    range: str | None = Field(None, max_length=100)


class LabLine(BaseModel):
    line: int
    decision: Literal["accept", "review"]
    status: Literal["above", "below", "within"] | None = None
    test: str | None = Field(None, max_length=120)
    as_read: LabAsRead
    reasons: list[str] = Field(default_factory=list, max_length=20)


class LabPage(BaseModel):
    name: str = Field(max_length=200)
    lines: list[LabLine] = Field(max_length=60)


class SummaryRequest(BaseModel):
    pages: list[SummaryPage] = Field(default_factory=list, max_length=20)
    labs: list[LabPage] = Field(default_factory=list, max_length=20, description="/v1/check?profile=lab_report results")
    age: int | None = Field(None, ge=0, le=120, description="Patient's age in years. Under 18, no line is accepted without a person.")


gemini = Gemini()


@app.post("/v1/summary", tags=["documents"])
def summary(body: SummaryRequest, _key=Depends(require_key)):
    """One summary for the doctor from several checked pages of one patient.

    Send each /v1/check result with a `name`. Set `decision` to `confirmed` (with the corrected medicine)
    or `left_out` for lines a person has decided. Unproven lines come back under `open`, never as medicines.
    Lab reports go in `labs`; their proven rows come back in `lab_results`.
    """
    if not body.pages and not body.labs:
        raise HTTPException(422, "Send at least one page or lab report.")
    return summarise([p.model_dump() for p in body.pages], gemini, body.age, [p.model_dump() for p in body.labs])


@app.get("/v1/samples", tags=["demo"])
def samples(limit: int = Query(24, le=150), profile: str = Query("prescription")):
    """Synthetic sample pages bundled with the repo, for trying the API."""
    if profile == "lab_report":
        pages = lab.sample_pages()[:limit]
        return {"samples": [{"id": c["id"], "tags": c["tags"], "image": f"/v1/samples/{c['id']}/image",
                             "lines": len(c["rows"])} for c in pages]}
    rows = list(ground_truth().values())
    order = list(DEMO_PAGES)
    rows.sort(key=lambda r: (order.index(r["id"]) if r["id"] in DEMO_PAGES else len(order), r["split"] != "test"))
    return {"samples": [{"id": r["id"], "tags": r["tags"], "image": f"/v1/samples/{r['id']}/image",
                         "lines": len(r["medicines"]), "demo": DEMO_PAGES.get(r["id"])} for r in rows[:limit]]}


@app.get("/v1/results", tags=["demo"])
def results():
    """Scores of the real Patram run on the test split. Never returns simulated numbers."""
    p = ROOT / "outputs" / "results_test.json"
    r = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if not r or r.get("mock"):
        return {"available": False}
    return {"available": True, **r}


@app.get("/v1/samples/{sample_id}/image", tags=["demo"])
def sample_image(sample_id: str):
    if not sample_id.replace("_", "").isalnum():
        raise HTTPException(404, "No such sample.")
    p = ROOT / "data" / ("lab" if sample_id.startswith("lab_") else "synth") / "images" / f"{sample_id}.jpg"
    if not p.exists():
        raise HTTPException(404, "No such sample.")
    return FileResponse(p, media_type="image/jpeg")


@app.exception_handler(Exception)
async def unhandled(_request, exc):
    return JSONResponse(status_code=500, content={"detail": "Internal error. See the server log."})


app.mount("/", StaticFiles(directory=str(ROOT / "api" / "static"), html=True), name="site")
