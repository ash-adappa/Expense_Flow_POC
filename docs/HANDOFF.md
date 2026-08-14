# ExpenseFlow — Handoff

Audience: whoever has to run, deploy, or operate this service without having written it.

## What it does

ExpenseFlow is a proof-of-concept expense submission and approval API with one user journey: submit an expense, normalise it to a base currency (INR), then approve or reject it. It ships with:

- A FastAPI HTTP API (`app/`) backed by a single SQLite file (`expenseflow.db`).
- A Streamlit UI (`ui/app.py`) that is a thin client of that API — it has no logic of its own and no direct DB access.
- An insights endpoint that calls the Anthropic API to turn the expense list into a short natural-language summary.

This is explicitly a PoC — there is no auth, no multi-user model, no migrations framework, and (see below) FX conversion isn't actually implemented yet.

## How it works

**Request flow:** `app/main.py` builds the FastAPI app, mounts two routers from `app/routes.py` (`/expenses`, `/reports`), and on the `startup` event calls `init_db()` (`app/db.py`), which runs `Base.metadata.create_all()` — i.e. it creates the `expenses` table if missing, and does nothing if it already exists. There is no migration tool; schema changes are made by editing `app/models.py` and either accepting `create_all`'s additive behavior or manually migrating/deleting `expenseflow.db`.

Each request gets its own SQLAlchemy `Session` via the `get_db()` dependency (`app/db.py`), opened and closed per-request — no connection pooling config beyond SQLAlchemy's defaults, `check_same_thread=False` is set so SQLite can be used from FastAPI's threadpool.

**Money handling:** amounts are stored as integers in minor units (see `docs/adr/0001-money-as-integer-minor-units.md`). `POST /expenses` is meant to convert `original_amount_minor` (in `original_currency`) into `base_amount_minor` (INR) using a fetched FX rate — **but this isn't wired up**: `app/routes.py` has a `TODO` and currently hardcodes `fx_rate = Decimal("1")` and copies the original amount straight into `base_amount_minor`, regardless of currency. Anyone deploying this as more than a demo needs to implement that before non-INR amounts are meaningful.

**Approve/reject race safety:** decisions use a single conditional `UPDATE ... WHERE id = :id AND status = 'PENDING'` rather than a read-then-write, so two concurrent decisions on the same expense can't both succeed — `rowcount == 0` distinguishes "not found" (404) from "already decided" (409).

**Insights:** `GET /reports/insights` (`app/insights.py`) sends a compact text summary of every expense in the DB to Claude (model `claude-sonnet-4-6`, hardcoded) and asks for a one-sentence summary plus three bullets, expecting strict JSON back. On any failure — missing API key, network/API error, or a response that doesn't parse into that exact shape after one retry — it returns a fixed fallback object instead of raising. The endpoint never 500s because of the AI call; it degrades silently.

## What a deployment engineer needs to know

**Process & runtime**
- Single Python process, run with `python -m uvicorn app.main:app`. The `--reload` flag used in local dev is dev-only and must not be used in any persistent deployment.
- No Dockerfile, CI config, or process manager config exists in this repo. There's nothing to reuse — packaging and process supervision (systemd, a container, whatever) is greenfield.
- No `/health` or root (`/`) route. Use `GET /docs` or `GET /openapi.json` (both are FastAPI defaults) as a liveness check if you need one.

**Persistence**
- The entire database is one SQLite file, `expenseflow.db`, created next to wherever the process is started (`sqlite:///./expenseflow.db`, a relative path — the working directory matters). It must live on a persistent volume; if it's lost, all expense history is lost with it (no backups/exports exist).
- SQLite is not built for multiple concurrent writers. Running more than one uvicorn worker/process against the same file is a correctness risk (writer lock contention, "database is locked" errors), not just a performance one. Scale this by moving to a real database, not by adding workers, if it ever needs concurrency beyond one process.
- There is no migrations tool. Deploying a model change to an existing `expenseflow.db` file only adds new tables/columns if SQLAlchemy's `create_all` can do it for free (new tables); anything else (column changes, renames) needs a manual, hand-written migration or a fresh DB file.

**Secrets & config**
- The only environment variable read anywhere is `ANTHROPIC_API_KEY` (loaded via `python-dotenv` from a `.env` file, or the real environment). It's optional at startup — the app runs fine without it — but `GET /reports/insights` silently returns a canned fallback message instead of a real summary if it's absent or invalid.
- Both `app/main.py` and `app/insights.py` call `load_dotenv(override=True)`. That means values in a local `.env` file take priority over whatever is already set in the process environment. Be careful if you set `ANTHROPIC_API_KEY` (or any future env var) via your deployment platform's secret mechanism and also ship a `.env` file — the `.env` wins. Prefer not shipping a `.env` at all in any environment where the platform injects secrets.
- No other secrets exist. There's no database credential (SQLite is just a file) and no auth token of any kind.

**Security posture**
- No authentication or authorization on any endpoint. Anyone who can reach the HTTP port can submit, list, approve, or reject any expense. Do not expose this directly to untrusted networks.
- No CORS configuration — browser clients other than same-origin will be blocked by default unless middleware is added.
- No rate limiting, no input size limits beyond field-level validation (e.g. `description` ≤ 255 chars).

**External dependencies**
- Outbound network access to the Anthropic API is required for `/reports/insights` to return real content (not the fallback). No other endpoint makes outbound calls. If Anthropic is unreachable, that one endpoint degrades gracefully; nothing else is affected.

**Testing / CI**
- There is currently no test suite (`python -m pytest -q` reports "no tests ran"). There is no CI pipeline in the repo. Don't assume any automated gate is catching regressions before this reaches you.

**Known functional gaps** (in addition to FX conversion above)
- No pagination on `GET /expenses` — it returns every row every time.
- No update/delete of an expense once submitted, and no way to un-decide an approved/rejected expense.
- No audit log beyond `submitted_at`/`decided_at` timestamps — no record of *who* approved/rejected something beyond what's in application logs (and there's no structured logging configured either, only Python's default logger used ad hoc in `app/insights.py`).
