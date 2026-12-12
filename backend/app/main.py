"""FastAPI app: compare two models side by side, judge them, collect feedback."""
import asyncio
import hashlib
import hmac
import json
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import ROOT, settings
from .db import Store
from .judge import run_judge, run_swap_check
from .llm import InferenceClient, InferenceError

STATIC_DIR = Path(os.environ.get("STATIC_DIR", ROOT / "frontend" / "dist"))

client: InferenceClient
store: Store
_models_cache: Dict[str, Any] = {"at": 0.0, "data": None}


@asynccontextmanager
async def lifespan(_: FastAPI):
    global client, store
    client = InferenceClient(settings.get("inference.base_url"), settings.api_key,
                             settings.get("inference.connect_timeout_s", 10))
    store = Store(settings.sqlite_path)
    yield
    await client.close()


app = FastAPI(title="Model Comparison", lifespan=lifespan)


# ---------- passphrase gate ----------
# Set APP_PASSPHRASE to require a shared passphrase; leave it unset (local dev) for no gate.
# The session cookie is "<expiry>.<hmac>". Changing APP_PASSPHRASE (or SESSION_SECRET) logs everyone out.

PASSPHRASE = os.environ.get("APP_PASSPHRASE") or None
SESSION_DAYS = float(os.environ.get("SESSION_DAYS", "30"))
_SESSION_KEY = hashlib.sha256(
    ("session:" + (os.environ.get("SESSION_SECRET") or PASSPHRASE or "")).encode()).digest()
COOKIE = "mc_session"
OPEN_PATHS = {"/api/health", "/api/session", "/api/login", "/api/logout"}


def _sign(exp: int) -> str:
    return hmac.new(_SESSION_KEY, str(exp).encode(), hashlib.sha256).hexdigest()


def _valid_session(token: Optional[str]) -> bool:
    if not token or "." not in token:
        return False
    exp, sig = token.split(".", 1)
    return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, _sign(int(exp)))


def _authed(request: Request) -> bool:
    return PASSPHRASE is None or _valid_session(request.cookies.get(COOKIE))


@app.middleware("http")
async def passphrase_gate(request: Request, call_next):
    path = request.url.path
    # The SPA shell and assets stay public so the login screen can load; all data lives under /api.
    if path.startswith("/api/") and path not in OPEN_PATHS and not _authed(request):
        return JSONResponse({"detail": "Passphrase required"}, status_code=401)
    return await call_next(request)


class LoginRequest(BaseModel):
    passphrase: str


@app.get("/api/session")
async def session(request: Request) -> Dict[str, bool]:
    return {"required": PASSPHRASE is not None, "authenticated": _authed(request)}


@app.post("/api/login")
async def login(body: LoginRequest, request: Request) -> JSONResponse:
    if PASSPHRASE is None:
        return JSONResponse({"ok": True})
    if not hmac.compare_digest(body.passphrase.encode(), PASSPHRASE.encode()):
        await asyncio.sleep(1)  # slow down guessing
        raise HTTPException(401, "Wrong passphrase")
    max_age = int(SESSION_DAYS * 86400)
    exp = int(time.time()) + max_age
    resp = JSONResponse({"ok": True})
    resp.set_cookie(COOKIE, f"{exp}.{_sign(exp)}", max_age=max_age, httponly=True, samesite="lax",
                    secure=request.url.scheme == "https")
    return resp


@app.post("/api/logout")
async def logout() -> JSONResponse:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


# ---------- config / catalog ----------

def _model_entry(mid: str, live: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = settings.models.get(mid, {})
    live = live or {}
    pricing = None
    if cfg.get("input") is not None and cfg.get("output") is not None:
        pricing = {"input": cfg["input"], "output": cfg["output"], "long_context": cfg.get("long_context")}
    return {"id": mid, "name": cfg.get("name") or mid, "family": settings.family(mid), "pricing": pricing,
            "context_length": live.get("context_length"), "max_output_tokens": live.get("max_output_tokens")}


async def _catalog() -> List[Dict[str, Any]]:
    ttl = settings.get("inference.models_cache_ttl_s", 600)
    if _models_cache["data"] is not None and time.time() - _models_cache["at"] < ttl:
        return _models_cache["data"]
    pattern = re.compile("|".join(re.escape(p) for p in settings.catalog.get("exclude_patterns", [])) or r"(?!)", re.I)
    models: List[Dict[str, Any]]
    cached_at = time.time()
    if settings.catalog.get("source", "live") == "live":
        try:
            live = await client.list_models()
            models = [_model_entry(m["id"], m) for m in live if not pattern.search(m["id"])]
        except Exception:
            models = [_model_entry(mid) for mid in settings.models]  # fall back to config
            cached_at = time.time() - ttl + 30  # retry the live list in 30s
    else:
        models = [_model_entry(mid) for mid in settings.models]
    models.sort(key=lambda m: (m["family"] or "~", m["name"].lower()))
    _models_cache.update(at=cached_at, data=models)
    return models


@app.get("/api/health")
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
async def get_config() -> Dict[str, Any]:
    return {
        "models": await _catalog(),
        "rubrics": [{"id": r["id"], "name": r["name"], "description": r["description"]} for r in settings.rubrics],
        "scenarios": settings.scenarios,
        "defaults": {
            "model_a": settings.get("ui.default_model_a"),
            "model_b": settings.get("ui.default_model_b"),
            "max_tokens": settings.get("generation.default_max_tokens"),
            "max_tokens_limit": settings.get("generation.max_tokens_limit"),
            "temperature": settings.get("generation.default_temperature"),
            "timeout_s": settings.get("timeouts.default_s"),
            "max_timeout_s": settings.get("timeouts.max_s"),
            "judge_model": settings.get("judge.default_model"),
            "history_limit": settings.get("ui.history_limit", 200),
        },
    }


# ---------- compare (streaming) ----------

class CompareRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    system_prompt: str = ""
    model_a: str
    model_b: str
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    timeout_s: Optional[float] = None


def _sse(obj: Dict[str, Any]) -> str:
    return f"data: {json.dumps(obj)}\n\n"


def _public(r: Dict[str, Any]) -> Dict[str, Any]:
    """Response metrics sent to the browser (content already streamed)."""
    out = {k: r.get(k) for k in ("model", "status", "error", "finish_reason", "ttft_ms", "latency_ms",
                                 "input_tokens", "output_tokens", "reasoning_tokens", "cost_usd")}
    out["tokens_per_s"] = (r["output_tokens"] / (r["latency_ms"] / 1000)
                           if r.get("output_tokens") and r.get("latency_ms") else None)
    return out


async def _run_slot(slot: str, model: str, messages: List[Dict[str, str]], params: Dict[str, Any],
                    timeout_s: float, queue: "asyncio.Queue[Dict[str, Any]]", r: Dict[str, Any]) -> None:
    t0 = time.perf_counter()
    content: List[str] = []
    reasoning: List[str] = []

    async def consume() -> None:
        async for ev in client.stream_chat(model, messages, **params):
            if ev["type"] in ("content", "reasoning"):
                if r["ttft_ms"] is None:
                    r["ttft_ms"] = (time.perf_counter() - t0) * 1000
                (content if ev["type"] == "content" else reasoning).append(ev["text"])
                await queue.put({"type": ev["type"], "slot": slot, "text": ev["text"]})
            elif ev["type"] == "end":
                r["finish_reason"] = ev["finish_reason"]
                if ev["usage"]:
                    r.update(ev["usage"])

    try:
        await asyncio.wait_for(consume(), timeout=timeout_s)
        r["status"] = "ok"
    except asyncio.TimeoutError:
        r.update(status="timeout", error=f"Timed out after {timeout_s:g}s (partial output kept)")
    except InferenceError as e:
        r.update(status="error", error=str(e))
    except Exception as e:  # network errors etc.
        r.update(status="error", error=f"{type(e).__name__}: {e}")
    finally:
        r["latency_ms"] = (time.perf_counter() - t0) * 1000
        r["content"], r["reasoning"] = "".join(content), "".join(reasoning)
        r["cost_usd"] = settings.cost(model, r.get("input_tokens"), r.get("output_tokens"))
        await queue.put({"type": "done", "slot": slot, "response": _public(r)})


@app.post("/api/compare")
async def compare(req: CompareRequest) -> StreamingResponse:
    max_tokens = min(req.max_tokens or settings.get("generation.default_max_tokens"),
                     settings.get("generation.max_tokens_limit"))
    temperature = req.temperature if req.temperature is not None else settings.get("generation.default_temperature")
    temperature = max(0.0, min(2.0, temperature))
    timeout_s = max(5.0, min(req.timeout_s or settings.get("timeouts.default_s"), settings.get("timeouts.max_s")))
    messages = ([{"role": "system", "content": req.system_prompt}] if req.system_prompt.strip() else []) + \
               [{"role": "user", "content": req.prompt}]
    params = {"max_tokens": max_tokens, "temperature": temperature}

    async def events():
        queue: "asyncio.Queue[Dict[str, Any]]" = asyncio.Queue()
        results = {slot: {"model": m, "status": "running", "error": None, "ttft_ms": None, "finish_reason": None,
                          "input_tokens": None, "output_tokens": None, "reasoning_tokens": None}
                   for slot, m in (("A", req.model_a), ("B", req.model_b))}
        tasks = [asyncio.create_task(_run_slot(s, r["model"], messages, params, timeout_s, queue, r))
                 for s, r in results.items()]
        try:
            yield _sse({"type": "start", "params": {**params, "timeout_s": timeout_s}})
            finished = 0
            while finished < len(tasks):
                ev = await queue.get()
                finished += ev["type"] == "done"
                yield _sse(ev)
            cid = await run_in_threadpool(store.save_comparison, req.system_prompt, req.prompt,
                                          {**params, "timeout_s": timeout_s}, results)
            yield _sse({"type": "saved", "comparison_id": cid})
        finally:
            for t in tasks:  # client disconnected / stopped: stop upstream calls
                t.cancel()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- judge ----------

class JudgeRequest(BaseModel):
    comparison_id: str
    judge_model: Optional[str] = None
    user_dimensions: str = ""
    swap_check: bool = False


@app.post("/api/judge")
async def judge(req: JudgeRequest) -> Dict[str, Any]:
    c = await run_in_threadpool(store.comparison, req.comparison_id)
    if not c:
        raise HTTPException(404, "comparison not found")
    if any(not (c["responses"].get(s) or {}).get("content") for s in ("A", "B")):
        raise HTTPException(400, "Both models need a response before judging.")
    judge_model = req.judge_model or settings.get("judge.default_model")
    try:
        if req.swap_check:
            out = await run_swap_check(client, judge_model, c, req.user_dimensions)
        else:
            out = await run_judge(client, judge_model, c, req.user_dimensions)
    except InferenceError as e:
        raise HTTPException(502, f"Judge call failed: {e}")
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(502, f"Judge did not return valid JSON: {e}")
    except Exception as e:
        raise HTTPException(502, f"Judge failed: {type(e).__name__}: {e}")
    jid = await run_in_threadpool(store.save_judgment, req.comparison_id, judge_model, req.user_dimensions,
                                  out["slot_order"], out["result"], out["latency_ms"], out["usage"], out["cost_usd"])
    saved = await run_in_threadpool(store.comparison, req.comparison_id)
    return next(j for j in saved["judgments"] if j["id"] == jid)


# ---------- feedback / history ----------

class FeedbackRequest(BaseModel):
    comparison_id: str
    preferred: str = Field(..., pattern="^(A|B|tie|both_bad)$")
    comment: str = ""


@app.post("/api/feedback")
async def feedback(req: FeedbackRequest) -> Dict[str, Any]:
    if not await run_in_threadpool(store.comparison, req.comparison_id):
        raise HTTPException(404, "comparison not found")
    return await run_in_threadpool(store.save_feedback, req.comparison_id, req.preferred, req.comment.strip())


@app.get("/api/history")
async def history(limit: Optional[int] = None) -> List[Dict[str, Any]]:
    return await run_in_threadpool(store.history, limit or settings.get("ui.history_limit", 200))


@app.get("/api/comparisons/{cid}")
async def get_comparison(cid: str) -> Dict[str, Any]:
    c = await run_in_threadpool(store.comparison, cid)
    if not c:
        raise HTTPException(404, "comparison not found")
    return c


@app.get("/api/export.jsonl")
async def export() -> StreamingResponse:
    ids = await run_in_threadpool(store.all_ids)

    async def lines():
        for cid in ids:
            c = await run_in_threadpool(store.comparison, cid)
            if c:
                yield json.dumps(c) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Content-Disposition": "attachment; filename=comparisons.jsonl"})


# ---------- frontend ----------

if (STATIC_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
async def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    index = STATIC_DIR / "index.html"
    if not index.exists():
        return {"detail": "Frontend not built. Run `npm run build` in frontend/ or use the Vite dev server."}
    return FileResponse(index)
