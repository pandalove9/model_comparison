"""LLM-as-judge: picks relevant rubrics, scores both responses, returns a verdict.

Bias controls: model names are hidden, A/B order is randomly shuffled, the judge is told
to ignore length/position, and scoring is per-rubric before an overall decision.
Optional swap check: judge in both orders and flag the verdict if it flips.
"""
import asyncio
import json
import random
import re
from typing import Any, Dict, List, Optional, Tuple

from .config import settings
from .llm import InferenceClient

WEIGHTS = {"high": 3, "medium": 2, "low": 1}

SYSTEM = """You are an impartial expert evaluator. You compare two AI responses to the same request and \
judge which one better serves the user. You do not know which models wrote them.

Rules:
- Judge substance, not style. Do not reward length, confidence or formatting for its own sake.
- The order of the responses is random and means nothing.
- Be specific: justify every score with concrete details from the responses.
- A response that was cut off, errored or refused when it should not have is penalised accordingly.
- Output ONLY one JSON object, no prose before or after it."""

TEMPLATE = """<rubric_library>
{library}
</rubric_library>

<user_dimensions>
{user_dims}
</user_dimensions>

<task_types>{task_types}</task_types>

<request>
{request}
</request>

<response_1{note_1}>
{resp_1}
</response_1>

<response_2{note_2}>
{resp_2}
</response_2>

Steps:
1. Classify the request into exactly one task_type from <task_types>.
2. Choose the {min_r}-{max_r} rubrics from <rubric_library> that matter most for THIS request.
   Then add EVERY item in <user_dimensions> as an extra rubric with source "user" and id "user_1", "user_2", ...
3. Give each rubric a weight (high | medium | low) for how much it matters here.
4. Score both responses 1-10 on each rubric, with a short comment that cites specifics.
5. Decide the overall winner by weighing the rubrics (not a plain average): "1", "2" or "tie".
6. Rate your confidence: high | medium | low.

Return JSON exactly in this shape:
{{
  "task_type": "<one of task_types>",
  "rubrics": [
    {{"id": "...", "name": "...", "source": "library|user", "weight": "high|medium|low",
      "why_relevant": "...", "score_1": 0, "score_2": 0, "comment": "..."}}
  ],
  "winner": "1|2|tie",
  "confidence": "high|medium|low",
  "summary": "<one sentence verdict a busy reader can act on>",
  "rationale": "<2-4 sentences explaining the decision>"
}}"""


def _library() -> str:
    return "\n".join(
        f"- {r['id']}: {r['name']} — {r['description']} (typical for: {', '.join(r.get('typical_for', []))})"
        for r in settings.rubrics)


def _user_dims(text: str) -> str:
    items = [s.strip(" -•\t") for s in re.split(r"[\n;]+", text or "") if s.strip(" -•\t")]
    return "\n".join(f"- {s}" for s in items) if items else "(none)"


def _request_text(system_prompt: str, prompt: str) -> str:
    parts = []
    if system_prompt:
        parts.append(f"[System prompt]\n{system_prompt}")
    parts.append(f"[User message]\n{prompt}")
    return "\n\n".join(parts)


def _resp_text(r: Dict[str, Any], limit: int) -> Tuple[str, str]:
    content = r.get("content") or ""
    notes = []
    if r.get("status") != "ok":
        notes.append(f'status="{r.get("status")}"')
    if r.get("finish_reason") == "length":
        notes.append('note="hit max_tokens, may be cut off"')
    if len(content) > limit:
        content = content[:limit] + "\n…[truncated for judging]"
        notes.append('note="truncated for judging"')
    return content or "(empty response)", (" " + " ".join(notes)) if notes else ""


def extract_json(text: str) -> Dict[str, Any]:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in judge output")
    return json.loads(text[start:end + 1])


def _score(v: Any) -> Optional[float]:
    try:
        return max(1.0, min(10.0, float(v)))
    except (TypeError, ValueError):
        return None


def _normalise(raw: Dict[str, Any], slot_order: List[str]) -> Dict[str, Any]:
    """Map anonymous 1/2 back to A/B, validate fields, add weighted totals."""
    to_slot = {"1": slot_order[0], "2": slot_order[1], "tie": "tie"}
    rubrics, totals, wsum = [], {"A": 0.0, "B": 0.0}, 0
    for r in raw.get("rubrics") or []:
        s1, s2 = _score(r.get("score_1")), _score(r.get("score_2"))
        weight = r.get("weight") if r.get("weight") in WEIGHTS else "medium"
        scores = {slot_order[0]: s1, slot_order[1]: s2}
        rubrics.append({
            "id": r.get("id"), "name": r.get("name") or r.get("id"),
            "source": "user" if r.get("source") == "user" else "library",
            "weight": weight, "why_relevant": r.get("why_relevant", ""),
            "score_a": scores["A"], "score_b": scores["B"], "comment": _relabel(r.get("comment", ""), slot_order),
        })
        if s1 is not None and s2 is not None:
            totals["A"] += WEIGHTS[weight] * scores["A"]
            totals["B"] += WEIGHTS[weight] * scores["B"]
            wsum += WEIGHTS[weight]
    task_type = raw.get("task_type") if raw.get("task_type") in settings.task_types else "other"
    return {
        "task_type": task_type,
        "rubrics": rubrics,
        "winner": to_slot.get(str(raw.get("winner")).strip().lower(), "tie"),
        "confidence": raw.get("confidence") if raw.get("confidence") in WEIGHTS else "medium",
        "summary": _relabel(raw.get("summary", ""), slot_order),
        "rationale": _relabel(raw.get("rationale", ""), slot_order),
        "weighted_score": {k: round(v / wsum, 2) for k, v in totals.items()} if wsum else None,
    }


def _relabel(text: str, slot_order: List[str]) -> str:
    """Rewrite 'Response 1/2' in judge prose to 'Response A/B' so it matches the UI."""
    mapping = {"1": slot_order[0], "2": slot_order[1]}
    text = re.sub(r"\b([Rr]esponse)[ _#]?([12])\b", lambda m: f"{m.group(1)} {mapping[m.group(2)]}", text or "")
    return re.sub(r"\bR([12])\b", lambda m: f"Response {mapping[m.group(1)]}", text)


async def run_swap_check(client: InferenceClient, judge_model: str, comparison: Dict[str, Any],
                         user_dimensions: str) -> Dict[str, Any]:
    """Judge twice with the order swapped. If the winner changes with position, the verdict
    is position-biased, so it is reported as inconclusive instead of picking one run."""
    first, second = await asyncio.gather(
        run_judge(client, judge_model, comparison, user_dimensions, ["A", "B"]),
        run_judge(client, judge_model, comparison, user_dimensions, ["B", "A"]))
    r1, r2 = first["result"], second["result"]
    consistent = r1["winner"] == r2["winner"]
    result = dict(r1)
    if r1["weighted_score"] and r2["weighted_score"]:
        result["weighted_score"] = {s: round((r1["weighted_score"][s] + r2["weighted_score"][s]) / 2, 2) for s in ("A", "B")}
    if not consistent:
        result["winner"], result["confidence"] = "inconclusive", "low"
    result["consistency"] = {
        "consistent": consistent,
        "runs": [{"order": first["slot_order"], "winner": r1["winner"], "confidence": r1["confidence"], "summary": r1["summary"]},
                 {"order": second["slot_order"], "winner": r2["winner"], "confidence": r2["confidence"], "summary": r2["summary"]}],
    }
    usage = {k: first["usage"][k] + second["usage"][k] for k in first["usage"]}
    costs = [first["cost_usd"], second["cost_usd"]]
    return {
        "result": result,
        "slot_order": first["slot_order"],
        "latency_ms": max(first["latency_ms"], second["latency_ms"]),  # the two calls run in parallel
        "usage": usage,
        "cost_usd": None if None in costs else sum(costs),
    }


async def run_judge(client: InferenceClient, judge_model: str, comparison: Dict[str, Any],
                    user_dimensions: str, slot_order: Optional[List[str]] = None) -> Dict[str, Any]:
    if slot_order is None:
        slot_order = random.sample(["A", "B"], 2)
    limit = settings.get("judge.max_chars_per_response", 40000)
    r1, n1 = _resp_text(comparison["responses"][slot_order[0]], limit)
    r2, n2 = _resp_text(comparison["responses"][slot_order[1]], limit)
    prompt = TEMPLATE.format(
        library=_library(), user_dims=_user_dims(user_dimensions), task_types=", ".join(settings.task_types),
        request=_request_text(comparison.get("system_prompt") or "", comparison["prompt"]),
        resp_1=r1, note_1=n1, resp_2=r2, note_2=n2,
        min_r=settings.get("judge.min_rubrics", 3), max_r=settings.get("judge.max_rubrics", 6))
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
    params = {"max_tokens": settings.get("judge.max_tokens", 8192), "temperature": settings.get("judge.temperature", 0)}
    timeout = settings.get("judge.timeout_s", 240)

    out = await client.chat(judge_model, messages, timeout_s=timeout, **params)
    latency, usage = out["latency_ms"], [out["usage"]]
    try:
        raw = extract_json(out["content"])
    except ValueError:
        # One retry: show the model its output and ask for JSON only.
        messages += [{"role": "assistant", "content": out["content"][:4000] or "(empty)"},
                     {"role": "user", "content": "That was not a valid JSON object. Return ONLY the JSON object."}]
        out = await client.chat(judge_model, messages, timeout_s=timeout, **params)
        latency += out["latency_ms"]
        usage.append(out["usage"])
        raw = extract_json(out["content"])  # let it raise if still invalid

    total_usage = {k: sum((u or {}).get(k) or 0 for u in usage) for k in ("input_tokens", "output_tokens")}
    return {
        "result": _normalise(raw, slot_order),
        "slot_order": slot_order,
        "latency_ms": latency,
        "usage": total_usage,
        "cost_usd": settings.cost(judge_model, total_usage["input_tokens"], total_usage["output_tokens"]),
    }
