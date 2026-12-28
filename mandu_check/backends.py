"""Swappable document-reading backends.

Pick one with the MANDU_BACKEND environment variable:

  patram   - Patram 1.5 loaded locally with transformers (needs a GPU and HF_TOKEN)
  playground - BharatGen's hosted Patram 1.5 API (the key from playground.bharatgen.com/vision/keys).
             Set PATRAM_API_KEY. The endpoint is OpenAI-compatible.
  openai   - any OpenAI-compatible vision endpoint: Patram served by vLLM, or another
             vision model. Set MANDU_OPENAI_BASE_URL, MANDU_OPENAI_MODEL, MANDU_OPENAI_API_KEY.
  cached   - no model at all: answers for the bundled synthetic sample pages from cached
             runs (real Patram outputs if present, otherwise the simulated mock outputs).
             Good for showing the demo on a laptop.

Every backend answers the same two calls, so the checker never knows which one ran.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import threading
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Backend:
    name = "base"
    confidence_available = True

    def ask(self, image, prompt: str, max_new_tokens: int = 700, context: dict | None = None) -> dict:
        """Return {"text", "mean_prob", "min_prob", "seconds"} for one question about one image."""
        raise NotImplementedError

    def describe(self) -> dict:
        return {"backend": self.name}


class PatramLocal(Backend):
    name = "patram"

    def __init__(self):
        from mandu_check.patram_run import Patram
        self.model = Patram()
        self.lock = threading.Lock()  # one GPU call at a time; requests arrive on several threads

    def ask(self, image, prompt, max_new_tokens=700, context=None):
        with self.lock:
            return self.model.ask(image, prompt, max_new_tokens=max_new_tokens)

    def describe(self):
        return {"backend": self.name, "model": os.getenv("PATRAM_MODEL", "bharatgenai/Patram1.5-7B")}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect, so the API key is only ever sent to the host it was set for."""
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class OpenAICompatible(Backend):
    """Chat-completions call with the page as a base64 image. Uses token logprobs for
    confidence when the server returns them; otherwise confidence checks are skipped
    by treating every answer as fully confident, which the API response says plainly."""
    name = "openai"

    def __init__(self):
        self.base_url = os.getenv("MANDU_OPENAI_BASE_URL", "http://localhost:8001/v1").rstrip("/")
        self.model = os.getenv("MANDU_OPENAI_MODEL", "bharatgenai/Patram1.5-7B")
        self.api_key = os.getenv("MANDU_OPENAI_API_KEY", "")
        self.timeout = float(os.getenv("MANDU_OPENAI_TIMEOUT", "120"))
        self.confidence_available = os.getenv("MANDU_OPENAI_LOGPROBS", "1") == "1"

    def ask(self, image, prompt, max_new_tokens=700, context=None):
        import math
        import time

        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=92)
        data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        body = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": max_new_tokens,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": data_url}},
                {"type": "text", "text": prompt},
            ]}],
        }
        if self.confidence_available:
            body["logprobs"] = True
        payload = json.dumps(body).encode()
        headers = {"Content-Type": "application/json",
                   **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {})}
        t0 = time.time()
        out, last_err = None, None
        for attempt in range(4):
            req = urllib.request.Request(self.base_url + "/chat/completions", data=payload, headers=headers)
            try:
                with _OPENER.open(req, timeout=self.timeout) as r:
                    out = json.loads(r.read().decode())
                break
            except urllib.error.HTTPError as e:
                detail = e.read()[:300].decode(errors="replace")
                if self.api_key:
                    detail = detail.replace(self.api_key, "[key]")
                last_err = OSError(f"HTTP {e.code} from {self.base_url}: {detail}")
                if e.code in (429, 500, 502, 503, 504):
                    time.sleep(2 * (attempt + 1) ** 2)
                    continue
                raise last_err
            except (urllib.error.URLError, TimeoutError) as e:
                last_err = OSError(f"could not reach {self.base_url}: {getattr(e, 'reason', e)}")
                time.sleep(2 * (attempt + 1))
        if out is None:
            raise last_err
        choice = out["choices"][0]
        text = (choice.get("message") or {}).get("content") or ""
        probs = []
        lp = choice.get("logprobs") or {}
        for tok in lp.get("content") or []:
            if tok.get("logprob") is not None:
                probs.append(math.exp(tok["logprob"]))
        if not probs:
            probs = [1.0]
            self.confidence_available = False
        return {"text": text.strip(), "mean_prob": round(sum(probs) / len(probs), 4),
                "min_prob": round(min(probs), 4), "seconds": round(time.time() - t0, 2)}

    def describe(self):
        return {"backend": self.name, "model": self.model, "base_url": self.base_url,
                "confidence_from_logprobs": self.confidence_available}


class Playground(OpenAICompatible):
    """BharatGen's hosted Patram 1.5. The default host is the one public projects use; check it
    against the Code example on playground.bharatgen.com and override with MANDU_OPENAI_BASE_URL."""
    name = "playground"

    def __init__(self):
        super().__init__()
        self.base_url = os.getenv("MANDU_OPENAI_BASE_URL", "https://api-fnvaqy8u.bharatgen.com/v1").rstrip("/")
        self.model = os.getenv("MANDU_OPENAI_MODEL", "patram1.5-7B")
        self.api_key = os.getenv("PATRAM_API_KEY") or os.getenv("MANDU_OPENAI_API_KEY", "")
        if not self.api_key:
            raise RuntimeError("Set PATRAM_API_KEY to your key from playground.bharatgen.com/vision/keys.")


class Cached(Backend):
    """Looks the uploaded page up among the bundled synthetic samples by its bytes."""
    name = "cached"

    def __init__(self):
        self.data = ROOT / "data" / "synth"
        real = ROOT / "outputs" / "pass1.jsonl"
        self.source = "patram" if real.exists() else "mock"
        out = ROOT / "outputs" if real.exists() else ROOT / "outputs" / "mock"
        self.p1 = {r["id"]: r for r in _jsonl(out / "pass1.jsonl")}
        self.p2 = {(r["id"], r["line"], r["field"]): r for r in _jsonl(out / "pass2.jsonl")}

    def page_id(self, image_bytes: bytes) -> str | None:
        return sample_hashes().get(hashlib.sha256(image_bytes).hexdigest())

    def ask(self, image, prompt, max_new_tokens=700, context=None):
        ctx = context or {}
        pid = ctx.get("page_id")
        if not pid:
            raise LookupError("The cached backend only knows the bundled sample pages. "
                              "Set MANDU_BACKEND=patram or openai to read new documents.")
        if ctx.get("field"):
            rec = self.p2.get((pid, ctx["line"], ctx["field"]))
        else:
            rec = self.p1.get(pid)
        if rec is None:
            return {"text": "", "mean_prob": 0.0, "min_prob": 0.0, "seconds": 0.0}
        return {k: rec[k] for k in ("text", "mean_prob", "min_prob", "seconds")}

    def describe(self):
        return {"backend": self.name, "answers_from": self.source,
                "note": "Simulated outputs, not Patram accuracy." if self.source == "mock" else
                        "Cached real Patram outputs for the sample pages."}


def _jsonl(path: Path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


@lru_cache(maxsize=1)
def sample_hashes() -> dict:
    out = {}
    for p in sorted((ROOT / "data" / "synth" / "images").glob("*.jpg")):
        out[hashlib.sha256(p.read_bytes()).hexdigest()] = p.stem
    return out


def make_backend(name: str | None = None) -> Backend:
    name = (name or os.getenv("MANDU_BACKEND", "cached")).lower()
    if name == "patram":
        return PatramLocal()
    if name == "openai":
        return OpenAICompatible()
    if name == "playground":
        return Playground()
    if name == "cached":
        return Cached()
    raise ValueError(f"unknown MANDU_BACKEND '{name}' (use playground, patram, openai or cached)")
