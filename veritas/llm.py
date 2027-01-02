"""The club's one model key. Swappable provider, usage metering, spending cap, tier rules.

Rules enforced here, not in prompts:
- On Gemini's free tier, Core and Personal material is never sent (Google may use free-tier data).
- Above the monthly cap, calls stop and ingestion waits in the queue.
- No model: everything still works from exact passages.
"""
from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone

import httpx

from . import db

PRICES = {  # USD per 1M tokens (input, output), from ai.google.dev pricing, Dec 2026
    "gemini-helium": (1.50, 7.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-transcribe-1": (1.25, 7.50),
    "gemini-embedding-001": (0.15, 0.0),
}


class ModelUnavailable(Exception):
    pass


class QuotaHit(ModelUnavailable):
    pass


def settings() -> dict:
    row = db.one("select settings from club where id = 1")
    s = dict(row["settings"]) if row else {}
    key = os.environ.get("GEMINI_API_KEY") or s.get("api_key")
    return {
        "provider": s.get("provider", "gemini" if key else "none"),
        "api_key": key,
        "tier": s.get("tier", "free"),
        "model": s.get("model", "gemini-helium"),
        "transcribe_model": s.get("transcribe_model", "gemini-transcribe-1"),
        "base_url": s.get("base_url"),          # OpenAI-compatible providers for companies
        "cap_usd": float(s.get("cap_usd", 5)),
        "from_env": bool(os.environ.get("GEMINI_API_KEY")),
    }


def status() -> dict:
    s = settings()
    month = db.one("""select coalesce(sum(cost_usd), 0) as cost, coalesce(sum(input_tokens), 0) as inp,
                             coalesce(sum(output_tokens), 0) as outp, count(*) as calls
                        from usage where at >= date_trunc('month', now())""")
    configured = s["provider"] != "none" and bool(s["api_key"])
    return {**{k: v for k, v in s.items() if k != "api_key"}, "configured": configured,
            "key_hint": ("…" + s["api_key"][-4:]) if s["api_key"] else None,
            "spent_usd": float(month["cost"]), "calls": month["calls"],
            "input_tokens": month["inp"], "output_tokens": month["outp"],
            "over_cap": float(month["cost"]) >= s["cap_usd"]}


def available() -> bool:
    st = status()
    return st["configured"] and not st["over_cap"]


def may_send(levels) -> bool:
    """Free tier: only Club and Team material may leave for the model."""
    s = settings()
    if s["provider"] == "none" or not s["api_key"]:
        return False
    if s["tier"] == "free" and any(l in ("core", "personal") for l in levels):
        return False
    return True


def _record(model: str, purpose: str, inp: int, out: int, ok=True, note=None):
    pin, pout = PRICES.get(model, (1.5, 7.5))
    cost = inp / 1e6 * pin + out / 1e6 * pout
    db.run("insert into usage (provider, model, purpose, input_tokens, output_tokens, cost_usd, ok, note) values (%s,%s,%s,%s,%s,%s,%s,%s)",
           (settings()["provider"], model, purpose, inp, out, cost, ok, note))


def _check():
    st = status()
    if not st["configured"]:
        raise ModelUnavailable("No model key configured")
    if st["over_cap"]:
        raise QuotaHit(f"Monthly cap of ${st['cap_usd']:.2f} reached")


def _gemini(payload: dict, purpose: str, model: str, timeout=60) -> str:
    s = settings()
    payload = {"model": model, "store": False, **payload}
    try:
        r = httpx.post("https://generativelanguage.googleapis.com/v1beta/interactions",
                       headers={"x-goog-api-key": s["api_key"], "Content-Type": "application/json"},
                       json=payload, timeout=timeout)
    except httpx.HTTPError as e:
        _record(model, purpose, 0, 0, ok=False, note=str(e)[:200])
        raise ModelUnavailable(str(e)) from e
    if r.status_code == 429:
        _record(model, purpose, 0, 0, ok=False, note="429 rate limit")
        raise QuotaHit("Rate limit or quota reached")
    if r.status_code >= 400:
        _record(model, purpose, 0, 0, ok=False, note=r.text[:200])
        raise ModelUnavailable(f"Model error {r.status_code}")
    data = r.json()
    usage = data.get("usage") or data.get("usage_metadata") or {}
    inp = usage.get("total_input_tokens") or usage.get("input_tokens") or usage.get("prompt_token_count") or 0
    out = usage.get("total_output_tokens") or usage.get("output_tokens") or usage.get("candidates_token_count") or 0
    _record(model, purpose, int(inp), int(out))
    if data.get("output_text"):
        return data["output_text"]
    texts = []
    for step in data.get("steps") or data.get("outputs") or []:
        for c in step.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text":
                texts.append(c.get("text", ""))
        if step.get("type") == "text" and step.get("text"):
            texts.append(step["text"])
    return "\n".join(texts)


def _openai(system: str, prompt: str, purpose: str, json_mode=True) -> str:
    s = settings()
    r = httpx.post(s["base_url"].rstrip("/") + "/chat/completions",
                   headers={"Authorization": f"Bearer {s['api_key']}"},
                   json={"model": s["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                         **({"response_format": {"type": "json_object"}} if json_mode else {})}, timeout=60)
    if r.status_code == 429:
        raise QuotaHit("Rate limit")
    r.raise_for_status()
    data = r.json()
    u = data.get("usage", {})
    _record(s["model"], purpose, u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
    return data["choices"][0]["message"]["content"]


def generate_json(purpose: str, system: str, prompt: str, schema: dict, levels=("club",)) -> dict:
    if not may_send(levels):
        raise ModelUnavailable("Not permitted for this material on the current tier")
    _check()
    s = settings()
    if s["provider"] == "openai":
        text = _openai(system, prompt + "\n\nReply with JSON matching this schema:\n" + json.dumps(schema), purpose)
    else:
        text = _gemini({"system_instruction": system, "input": prompt,
                        "generation_config": {"thinking_level": "low"},
                        "response_format": {"type": "text", "mime_type": "application/json", "schema": schema}},
                       purpose, s["model"])
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ModelUnavailable("Model returned invalid JSON") from e


def read_image(purpose: str, data: bytes, mime: str, levels=("club",)) -> str:
    """Text in a photo of a bill or poster, copied as written."""
    if not may_send(levels):
        raise ModelUnavailable("Not permitted on the current tier")
    _check()
    s = settings()
    return _gemini({"input": [{"type": "image", "data": base64.b64encode(data).decode(), "mime_type": mime},
                              {"type": "text", "text": "Copy all text in this image exactly as written, line by line. "
                                                       "Do not summarise, correct or convert any number. Output plain text only."}]},
                   purpose, s["model"])


def transcribe(data: bytes, mime: str, levels=("club",)) -> str:
    """Meeting audio to text with speakers separated (diarization works up to 15 minutes per request)."""
    if not may_send(levels):
        raise ModelUnavailable("Not permitted on the current tier")
    _check()
    s = settings()
    return _gemini({"input": [{"type": "audio", "data": base64.b64encode(data).decode(), "mime_type": mime}],
                    "generation_config": {"transcription_config": {"mode": {"type": "verbatim", "diarization_mode": "speaker"}}}},
                   "transcription", s["transcribe_model"], timeout=300)


def now():
    return datetime.now(timezone.utc)


EMBED_MODEL = "gemini-embedding-001"
EMBED_DIM = 768


def embed(texts: list[str], task: str = "RETRIEVAL_DOCUMENT", levels=("club",)) -> list[list[float]]:
    """Vectors for semantic search. Same tier rules as everything else: Core never leaves on the free tier."""
    if not texts or not may_send(levels):
        raise ModelUnavailable("Not permitted")
    _check()
    s = settings()
    if s["provider"] != "gemini":
        raise ModelUnavailable("Embeddings are set up for Gemini only")
    body = {"requests": [{"model": f"models/{EMBED_MODEL}", "content": {"parts": [{"text": t[:8000]}]}, "taskType": task,
                          "outputDimensionality": EMBED_DIM} for t in texts]}
    try:
        r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{EMBED_MODEL}:batchEmbedContents",
                       headers={"x-goog-api-key": s["api_key"]}, json=body, timeout=60)
    except httpx.HTTPError as e:
        raise ModelUnavailable(str(e)) from e
    if r.status_code == 429:
        raise QuotaHit("Rate limit")
    if r.status_code >= 400:
        raise ModelUnavailable(f"Embedding error {r.status_code}")
    _record(EMBED_MODEL, "embedding", sum(len(t) for t in texts) // 4, 0)
    return [e["values"] for e in r.json().get("embeddings", [])]
