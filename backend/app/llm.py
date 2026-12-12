"""Thin adapter over DigitalOcean's OpenAI-compatible inference API.

Kept deliberately small: one class, two calls (streaming + non-streaming). Adding a
direct provider later means adding another class with the same two methods.
"""
import json
import time
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx


class InferenceError(Exception):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def _error_message(status: int, body: bytes) -> str:
    try:
        d = json.loads(body)
        msg = (d.get("error") or {}).get("message") or d.get("message")
        if msg:
            return f"{msg} (HTTP {status})"
    except Exception:
        pass
    return f"HTTP {status}: {body[:200].decode(errors='replace')}"


def parse_usage(u: Optional[Dict[str, Any]]) -> Optional[Dict[str, Optional[int]]]:
    if not u:
        return None
    return {
        "input_tokens": u.get("prompt_tokens"),
        "output_tokens": u.get("completion_tokens"),
        "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
    }


class InferenceClient:
    def __init__(self, base_url: str, api_key: str, connect_timeout_s: float = 10):
        # Read timeout is unbounded here; callers enforce total deadlines themselves.
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(None, connect=connect_timeout_s),
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def list_models(self) -> List[Dict[str, Any]]:
        r = await self._http.get("/models", timeout=30)
        if r.status_code != 200:
            raise InferenceError(_error_message(r.status_code, r.content), r.status_code)
        return r.json().get("data", [])

    async def stream_chat(self, model: str, messages: List[Dict[str, str]], **params: Any) -> AsyncIterator[Dict[str, Any]]:
        """Yields {"type": "reasoning"|"content", "text"} and finally {"type": "end", usage, finish_reason}."""
        body = {"model": model, "messages": messages, "stream": True,
                "stream_options": {"include_usage": True}, **params}
        usage, finish = None, None
        async with self._http.stream("POST", "/chat/completions", json=body) as r:
            if r.status_code != 200:
                raise InferenceError(_error_message(r.status_code, await r.aread()), r.status_code)
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if not payload or payload == "[DONE]":
                    continue
                ev = json.loads(payload)
                if ev.get("error"):
                    raise InferenceError((ev["error"] or {}).get("message") or "stream error")
                if ev.get("usage"):
                    usage = ev["usage"]
                for choice in ev.get("choices") or []:
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
                    delta = choice.get("delta") or {}
                    if delta.get("reasoning_content"):
                        yield {"type": "reasoning", "text": delta["reasoning_content"]}
                    if delta.get("content"):
                        yield {"type": "content", "text": delta["content"]}
        yield {"type": "end", "usage": parse_usage(usage), "finish_reason": finish}

    async def chat(self, model: str, messages: List[Dict[str, str]], timeout_s: float, **params: Any) -> Dict[str, Any]:
        t0 = time.perf_counter()
        r = await self._http.post("/chat/completions", json={"model": model, "messages": messages, **params},
                                  timeout=httpx.Timeout(timeout_s, connect=10))
        if r.status_code != 200:
            raise InferenceError(_error_message(r.status_code, r.content), r.status_code)
        d = r.json()
        choice = (d.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        return {
            "content": msg.get("content") or "",
            "finish_reason": choice.get("finish_reason"),
            "usage": parse_usage(d.get("usage")),
            "latency_ms": (time.perf_counter() - t0) * 1000,
        }
