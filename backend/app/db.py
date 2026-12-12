"""SQLite storage for comparisons, judge verdicts and user feedback.

On DO App Platform the file lives on the container's ephemeral disk: it is wiped on
redeploy/restart and is per-instance, so run a single instance.
"""
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS comparisons (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  system_prompt TEXT,
  prompt TEXT NOT NULL,
  params TEXT NOT NULL,
  model_a TEXT NOT NULL,
  model_b TEXT NOT NULL,
  task_type TEXT
);
CREATE TABLE IF NOT EXISTS responses (
  comparison_id TEXT NOT NULL REFERENCES comparisons(id) ON DELETE CASCADE,
  slot TEXT NOT NULL,
  model TEXT NOT NULL,
  status TEXT NOT NULL,
  error TEXT,
  content TEXT,
  reasoning TEXT,
  finish_reason TEXT,
  ttft_ms REAL,
  latency_ms REAL,
  input_tokens INTEGER,
  output_tokens INTEGER,
  reasoning_tokens INTEGER,
  cost_usd REAL,
  PRIMARY KEY (comparison_id, slot)
);
CREATE TABLE IF NOT EXISTS judgments (
  id TEXT PRIMARY KEY,
  comparison_id TEXT NOT NULL REFERENCES comparisons(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  judge_model TEXT NOT NULL,
  user_dimensions TEXT,
  slot_order TEXT NOT NULL,
  task_type TEXT,
  winner TEXT,
  confidence TEXT,
  result TEXT NOT NULL,
  latency_ms REAL,
  input_tokens INTEGER,
  output_tokens INTEGER,
  cost_usd REAL
);
CREATE TABLE IF NOT EXISTS feedback (
  comparison_id TEXT PRIMARY KEY REFERENCES comparisons(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  preferred TEXT NOT NULL,
  judgment_id TEXT,
  judge_winner TEXT,
  agrees_with_judge INTEGER,
  comment TEXT
);
CREATE INDEX IF NOT EXISTS idx_judgments_cmp ON judgments(comparison_id, created_at);
"""

RESPONSE_FIELDS = ["model", "status", "error", "content", "reasoning", "finish_reason", "ttft_ms",
                   "latency_ms", "input_tokens", "output_tokens", "reasoning_tokens", "cost_usd"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)

    def _q(self, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    # --- writes ---
    def save_comparison(self, system_prompt: str, prompt: str, params: Dict[str, Any],
                        responses: Dict[str, Dict[str, Any]]) -> str:
        cid = uuid.uuid4().hex[:12]
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO comparisons (id, created_at, system_prompt, prompt, params, model_a, model_b) VALUES (?,?,?,?,?,?,?)",
                (cid, _now(), system_prompt, prompt, json.dumps(params), responses["A"]["model"], responses["B"]["model"]))
            for slot, r in responses.items():
                self._conn.execute(
                    f"INSERT INTO responses (comparison_id, slot, {', '.join(RESPONSE_FIELDS)}) "
                    f"VALUES (?, ?, {', '.join('?' * len(RESPONSE_FIELDS))})",
                    (cid, slot, *[r.get(f) for f in RESPONSE_FIELDS]))
        return cid

    def save_judgment(self, comparison_id: str, judge_model: str, user_dimensions: str, slot_order: List[str],
                      result: Dict[str, Any], latency_ms: float, usage: Optional[Dict[str, Any]],
                      cost_usd: Optional[float]) -> str:
        jid = uuid.uuid4().hex[:12]
        usage = usage or {}
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO judgments (id, comparison_id, created_at, judge_model, user_dimensions, slot_order, task_type, "
                "winner, confidence, result, latency_ms, input_tokens, output_tokens, cost_usd) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (jid, comparison_id, _now(), judge_model, user_dimensions, json.dumps(slot_order), result.get("task_type"),
                 result.get("winner"), result.get("confidence"), json.dumps(result), latency_ms,
                 usage.get("input_tokens"), usage.get("output_tokens"), cost_usd))
            self._conn.execute("UPDATE comparisons SET task_type = ? WHERE id = ?", (result.get("task_type"), comparison_id))
        return jid

    def save_feedback(self, comparison_id: str, preferred: str, comment: str) -> Dict[str, Any]:
        """Upsert. Agreement is derived from the latest judgment, not asked from the user."""
        j = self.latest_judgment(comparison_id)
        judge_winner = j["winner"] if j else None
        agrees = None
        # An inconclusive (order-dependent) verdict can't be agreed or disagreed with.
        if judge_winner in ("A", "B", "tie") and preferred in ("A", "B", "tie"):
            agrees = int(preferred == judge_winner)
        row = (comparison_id, _now(), preferred, j["id"] if j else None, judge_winner, agrees, comment)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO feedback (comparison_id, created_at, preferred, judgment_id, judge_winner, agrees_with_judge, comment) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(comparison_id) DO UPDATE SET created_at=excluded.created_at, "
                "preferred=excluded.preferred, judgment_id=excluded.judgment_id, judge_winner=excluded.judge_winner, "
                "agrees_with_judge=excluded.agrees_with_judge, comment=excluded.comment", row)
        return self.feedback(comparison_id)

    # --- reads ---
    def comparison(self, cid: str) -> Optional[Dict[str, Any]]:
        rows = self._q("SELECT * FROM comparisons WHERE id = ?", (cid,))
        if not rows:
            return None
        c = rows[0]
        c["params"] = json.loads(c["params"])
        c["responses"] = {r["slot"]: r for r in self._q("SELECT * FROM responses WHERE comparison_id = ?", (cid,))}
        c["judgments"] = [self._judgment_row(j) for j in self._q(
            "SELECT * FROM judgments WHERE comparison_id = ? ORDER BY created_at DESC", (cid,))]
        c["feedback"] = self.feedback(cid)
        return c

    def latest_judgment(self, cid: str) -> Optional[Dict[str, Any]]:
        rows = self._q("SELECT * FROM judgments WHERE comparison_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (cid,))
        return self._judgment_row(rows[0]) if rows else None

    def feedback(self, cid: str) -> Optional[Dict[str, Any]]:
        rows = self._q("SELECT * FROM feedback WHERE comparison_id = ?", (cid,))
        return rows[0] if rows else None

    @staticmethod
    def _judgment_row(j: Dict[str, Any]) -> Dict[str, Any]:
        j["result"] = json.loads(j["result"])
        j["slot_order"] = json.loads(j["slot_order"])
        return j

    def history(self, limit: int) -> List[Dict[str, Any]]:
        return self._q("""
            SELECT c.id, c.created_at, c.prompt, c.model_a, c.model_b, c.task_type,
                   (SELECT SUM(cost_usd) FROM responses r WHERE r.comparison_id = c.id) AS cost_usd,
                   j.judge_model, j.winner AS judge_winner, j.confidence AS judge_confidence,
                   f.preferred, f.agrees_with_judge, f.comment
            FROM comparisons c
            LEFT JOIN judgments j ON j.id = (SELECT id FROM judgments WHERE comparison_id = c.id
                                             ORDER BY created_at DESC, rowid DESC LIMIT 1)
            LEFT JOIN feedback f ON f.comparison_id = c.id
            ORDER BY c.created_at DESC, c.rowid DESC LIMIT ?""", (limit,))

    def all_ids(self) -> List[str]:
        return [r["id"] for r in self._q("SELECT id FROM comparisons ORDER BY created_at")]
