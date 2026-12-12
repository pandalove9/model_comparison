"""Loads config/*.yaml, applies env-var overrides, and exposes pricing helpers."""
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(os.environ.get("CONFIG_DIR", ROOT / "config"))

# env var -> (dotted path in app.yaml, type)
ENV_OVERRIDES = {
    "DO_INFERENCE_BASE_URL": ("inference.base_url", str),
    "DEFAULT_MAX_TOKENS": ("generation.default_max_tokens", int),
    "DEFAULT_TEMPERATURE": ("generation.default_temperature", float),
    "REQUEST_TIMEOUT_S": ("timeouts.default_s", float),
    "MAX_TIMEOUT_S": ("timeouts.max_s", float),
    "DEFAULT_JUDGE_MODEL": ("judge.default_model", str),
    "JUDGE_TIMEOUT_S": ("judge.timeout_s", float),
    "JUDGE_MAX_TOKENS": ("judge.max_tokens", int),
    "SQLITE_PATH": ("storage.sqlite_path", str),
    "DEFAULT_MODEL_A": ("ui.default_model_a", str),
    "DEFAULT_MODEL_B": ("ui.default_model_b", str),
}


def _load_dotenv() -> None:
    """Minimal .env loader for local dev; real env vars win."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _set(d: Dict[str, Any], dotted: str, value: Any) -> None:
    *parents, leaf = dotted.split(".")
    for p in parents:
        d = d.setdefault(p, {})
    d[leaf] = value


def _yaml(name: str) -> Dict[str, Any]:
    with open(CONFIG_DIR / name) as f:
        return yaml.safe_load(f) or {}


class Settings:
    def __init__(self) -> None:
        _load_dotenv()
        self.app = _yaml("app.yaml")
        for env, (path, cast) in ENV_OVERRIDES.items():
            if os.environ.get(env):
                _set(self.app, path, cast(os.environ[env]))

        models_cfg = _yaml("models.yaml")
        self.catalog = models_cfg.get("catalog", {})
        self.families: Dict[str, List[str]] = models_cfg.get("families", {})
        self.models: Dict[str, Dict[str, Any]] = models_cfg.get("models", {})

        rub = _yaml("rubrics.yaml")
        self.rubrics: List[Dict[str, Any]] = rub.get("rubrics", [])
        self.task_types: List[str] = rub.get("task_types", ["other"])

        sc = _yaml("scenarios.yaml") if (CONFIG_DIR / "scenarios.yaml").exists() else {}
        self.scenarios: List[Dict[str, Any]] = sc.get("scenarios", [])

        self.api_key = os.environ.get("DO_KEY") or os.environ.get("DO_MODEL_ACCESS_KEY")
        if not self.api_key:
            raise SystemExit("DO_KEY is not set (env var or .env)")

        db = Path(self.get("storage.sqlite_path"))
        self.sqlite_path = db if db.is_absolute() else ROOT / db

    def get(self, dotted: str, default: Any = None) -> Any:
        d: Any = self.app
        for p in dotted.split("."):
            if not isinstance(d, dict) or p not in d:
                return default
            d = d[p]
        return d

    def family(self, model_id: str) -> Optional[str]:
        mid = model_id.lower()
        for fam, keys in self.families.items():
            if any(mid.startswith(k.lower()) or k.lower() in mid for k in keys):
                return fam
        return None

    def cost(self, model_id: str, input_tokens: Optional[int], output_tokens: Optional[int]) -> Optional[float]:
        """USD cost from configured per-1M prices; None if price or usage is unknown."""
        p = self.models.get(model_id)
        if not p or input_tokens is None or output_tokens is None:
            return None
        rate_in, rate_out = p.get("input"), p.get("output")
        lc = p.get("long_context")
        if lc and input_tokens > lc.get("threshold", float("inf")):
            rate_in, rate_out = lc.get("input", rate_in), lc.get("output", rate_out)
        if rate_in is None or rate_out is None:
            return None
        return (input_tokens * rate_in + output_tokens * rate_out) / 1_000_000


settings = Settings()
