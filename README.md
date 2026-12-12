# Model Comparison (PoC)

Run one prompt against two models side by side, optionally have an LLM judge score both on
rubrics chosen for the task, and record which answer the user preferred.

## Run locally

```bash
cp .env.example .env            # set DO_KEY
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
(cd frontend && npm install && npm run build)
cd backend && ../.venv/bin/uvicorn app.main:app --port 8000
# open http://localhost:8000
```

Frontend hot reload: run the backend as above, then `cd frontend && npm run dev` (Vite proxies `/api` to :8000).

## Deploy to DigitalOcean App Platform

1. Push to GitHub. Set `github.repo` in [.do/app.yaml](.do/app.yaml).
2. `doctl apps create --spec .do/app.yaml`, or create the app in the console from the repo (it detects the Dockerfile).
3. Set `DO_KEY` as an encrypted env var in the console.
4. Keep **1 instance**. SQLite lives on the container's ephemeral disk: it is wiped on redeploy/restart and is not shared between instances.

## Configuration

| File | What |
|---|---|
| [config/app.yaml](config/app.yaml) | base URL, timeouts, generation defaults, judge defaults, default models, SQLite path |
| [config/models.yaml](config/models.yaml) | model catalog source (live/config), hidden patterns, families, **per-1M-token pricing** |
| [config/rubrics.yaml](config/rubrics.yaml) | rubric library and task types the judge chooses from |
| [config/scenarios.yaml](config/scenarios.yaml) | sample scenarios in the UI picker (system prompt, prompt, judge dimensions) |
| env vars | `DO_KEY` (required) plus overrides listed in [.env.example](.env.example) |

Timeout, max tokens and temperature can also be changed per run in the UI (**Advanced**), capped by `timeouts.max_s` and `generation.max_tokens_limit`.

## How it works

- `POST /api/compare` streams both models in parallel over SSE. Each model has its own deadline; if it hits the deadline, its partial output is kept. Finished runs are saved to SQLite.
- `POST /api/judge` sends the two answers, anonymised and in random order, to the chosen judge model. The judge classifies the task type, picks 3–6 relevant rubrics, adds the user's own dimensions, scores both answers 1–10 per rubric, and returns the winner, its confidence and its rationale. The task type is stored but not shown in the UI.
  With **swap check** on, the judge runs twice in parallel, once in each order. If the winner changes with the order, the verdict is marked *inconclusive* (position bias) and isn't counted for human–judge agreement.
- `POST /api/feedback` stores the user's pick. Agreement with the judge is computed automatically.
- `GET /api/history`, `GET /api/comparisons/{id}` and `GET /api/export.jsonl` power the Feedback & history tab and the export.

Code: [backend/app/](backend/app/) (FastAPI, thin OpenAI-compatible adapter, judge, SQLite) and [frontend/src/](frontend/src/) (React + Vite).