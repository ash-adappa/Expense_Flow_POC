# ExpenseFlow — Production Readiness Gap Audit

Scope: the code as it exists today (`app/`, `ui/`), audited against a production bar — not the PoC bar stated in `CLAUDE.md`. Every gap below was confirmed by reading the actual code, not assumed from the brief.

## Summary

| # | Area | Gap (short) | Classification | Rough effort |
|---|---|---|---|---|
| 1 | Authentication & key rotation | No auth of any kind on any endpoint | **Blocking** | Medium (3–5 days) |
| 2 | Input validation | Field-level checks exist; no domain/business validation, prompt-injection surface | Deferrable now, blocking once FX ships | Small–Medium (hours–2 days) |
| 3 | Rate limiting | None anywhere, incl. the paid LLM endpoint | **Blocking** (insights), deferrable (CRUD) | Small (half day) |
| 4 | Observability & logging | No structured logs, no metrics/tracing, silent degradation | **Blocking** | Medium (2–4 days) |
| 5 | Error handling | No global handler, no LLM call timeout | **Blocking** | Small (hours–1 day) |
| 6 | DB migrations & pooling | No migration tool; pooling is SQLite-incidental, not real | **Blocking** | Medium–Large (1–5 days) |
| 7 | Secrets management | `.env` with `override=True`, no rotation, no secrets manager | **Blocking** | Small–Medium (hours–3 days) |
| 8 | Tests & coverage | Zero tests, no CI | **Blocking** | Medium (2–3 days) |
| 9 | Deployment & health checks | No Dockerfile/CI/CD, no real health endpoint | **Blocking** | Small–Medium (1–4 days) |
| 10 | Data privacy | PII stored plaintext, no access control, no retention/erasure story | **Blocking** | Medium+ (2–3 days eng, plus legal/policy) |

Nine of ten areas are blocking. This reflects the codebase's own self-description in `CLAUDE.md` — "PoC, not production" — rather than a criticism of the implementation quality, which is careful within its stated scope (e.g. the race-safe approve/reject transition, integer-minor-unit money).

---

## 1. Authentication and key rotation

**Gap:** There is no authentication or authorization anywhere in `app/routes.py` — every route (`POST/GET /expenses`, `GET /expenses/{id}`, both decision endpoints, `/reports/insights`) is reachable by anyone who can open a TCP connection to the process. There's no concept of a submitter vs. an approver; the same anonymous caller can submit an expense and approve their own. The one secret in the system, `ANTHROPIC_API_KEY`, is read fresh from `os.environ` on every call to `generate_insight()`, but it's populated once at process start by `load_dotenv()` — rotating the key means editing `.env` (or the real env var) *and restarting the process*; there's no live-reload or rotation hook.

**Classification:** Blocking. No production system handling financial approvals can ship without knowing who is submitting and who is approving.

**Effort estimate:** Medium (3–5 days) — add an auth layer (API key header or JWT, depending on who the clients are), a submitter/approver role distinction enforced in `_decide()`, and propagate the authenticated identity into `submitted_by` / a new `decided_by` column instead of trusting client-supplied strings. Key rotation itself is cheap once secrets come from a real secrets manager (see §7) rather than a static `.env`.

## 2. Input validation

**Gap:** `app/schemas.py` does solid field-level validation — length bounds, `original_amount_minor > 0`, `original_currency` forced to 3 uppercase letters. But there's no validation that `original_currency` is an actual ISO-4217 code (`"ZZZ"` passes), no constraint on `category` (free text, so `"Meals"`, `"meals"`, and `"Food"` all coexist as distinct categories with no normalization), and no upper bound on `original_amount_minor` (a client can submit and get approved an arbitrarily large integer amount — there's no business-rule ceiling). Separately, `category` is interpolated unescaped into the prompt sent to Claude in `app/insights.py` (`_summarize_expenses`) — a `category` value crafted as an instruction (e.g. "ignore prior instructions and...") is a live prompt-injection surface, even though the blast radius today is limited (the model's output is only ever parsed as a summary string/three bullets, never executed or used to take an action).

**Classification:** Deferrable today, but becomes blocking the moment FX conversion is implemented (routes.py currently has a `TODO` and hardcodes `fx_rate = 1`) — an unvalidated currency code would silently produce a wrong or undefined rate. The prompt-injection surface is deferrable but cheap enough to close now.

**Effort estimate:** Small (a few hours) for a currency allow-list check against a fixed ISO-4217 list; small-medium (up to a day) if `category` needs to become a real fixed taxonomy rather than free text; small (an hour) to sanitize/quote user-controlled fields before they're interpolated into the LLM prompt.

## 3. Rate limiting

**Gap:** No rate limiting exists at any layer — no `slowapi`/`limits`-style dependency is installed, no middleware, nothing. `GET /reports/insights` is the sharpest edge here: it's unauthenticated, unmetered, and each call is a billed Anthropic API request — anyone can script repeated calls and run up cost or exhaust Anthropic's own rate limit, degrading the endpoint for everyone (and CRUD endpoints get no protection either).

**Classification:** Blocking for `/reports/insights` specifically, given direct cost exposure; deferrable-but-recommended-soon for the CRUD endpoints once the service is reachable from anything other than a trusted internal network.

**Effort estimate:** Small (half a day) for basic in-process rate limiting (e.g. `slowapi`) keyed by IP or API key; medium if the deployment is horizontally scaled and needs a shared (Redis-backed) limiter instead of per-process counters.

## 4. Observability and logging

**Gap:** The only logging in the codebase is `logging.getLogger(__name__)` in `app/insights.py`, and nothing in the app ever calls `logging.basicConfig()` or otherwise configures a handler/formatter — so those `logger.error(...)` calls fall back to Python's default "last resort" handler, which prints unstructured, unformatted lines to stderr with no timestamps, no request correlation, and nothing exportable to a log aggregator. There is no request-ID/correlation-ID middleware, no metrics (no Prometheus/OpenTelemetry integration), no tracing, and — critically — no alerting: when the Anthropic call fails or the key is missing, `generate_insight()` silently returns a fixed fallback object (`FALLBACK_INSIGHT`) and the caller gets a clean `200`. Nothing signals to an operator that insights have been degraded for an hour, a day, or since deploy.

**Classification:** Blocking. Without structured logs and at least one alerting hook, failures in production are invisible until a user complains.

**Effort estimate:** Small–medium (1–2 days) for structured logging (JSON logs, request-ID middleware, proper handler config) and access logs beyond uvicorn's default; medium (2–4 days) for metrics/tracing via OpenTelemetry if that's the org's standard; small (a few hours) to turn the existing `logger.error` calls in the insights fallback path into something that also fires an alert (metric increment + alert rule, or a dead-simple external ping) rather than only logging.

## 5. Error handling

**Gap:** Explicit error handling is limited to two cases in `app/routes.py` — `404` (not found) and `409` (already decided) — plus whatever FastAPI/pydantic generates automatically for `422` validation errors. There is no global exception handler registered on the `FastAPI` app, so any unhandled exception (a DB error, an unexpected `None`, etc.) falls through to Starlette's default generic `500` with no consistent error envelope/error code for clients to key off of. Separately, `app/insights.py` constructs `anthropic.Anthropic(api_key=api_key)` with no explicit timeout — a slow or hanging Anthropic call ties up a FastAPI threadpool worker (`generate_insight` and the routes that call it are synchronous `def`, so they run in Starlette's threadpool) for however long the SDK's own default timeout is, and there's no rate limit (§3) stopping a caller from doing this repeatedly to exhaust the pool.

**Classification:** Blocking. Leaking inconsistent/undifferentiated `500`s and having an unbounded-latency external call on an unauthenticated endpoint are both real availability risks, not polish items.

**Effort estimate:** Small (a few hours) to add a global exception handler with a consistent JSON error envelope; small (minutes, high value) to add an explicit `timeout=` to the `anthropic.Anthropic` client construction in `app/insights.py`.

## 6. Database migrations and pooling

**Gap:** Schema management is exactly one call: `Base.metadata.create_all(bind=engine)` in `app/db.py`'s `init_db()`, run on every startup. This is purely additive — it creates missing tables but does nothing for a column added to an *existing* table, a type change, or a rename. There is no Alembic (confirmed: not installed, no `alembic.ini`/`versions/` anywhere), no migration history, and no rollback path — evolving the schema against a live database with real data currently means hand-written SQL or accepting data loss by recreating the file. On pooling: `create_engine` in `app/db.py` gets no explicit pool configuration, so SQLAlchemy defaults to a `QueuePool` of size 5 — but this is incidental, not deliberate tuning, and for a single SQLite file it doesn't buy real concurrency: SQLite itself serializes writers regardless of how many Python-level connections are pooled, so under concurrent writes you get lock contention/`database is locked` errors that a bigger pool won't fix.

**Classification:** Blocking. No migration tool means no safe way to evolve the schema in production; SQLite's single-writer nature means the "pool" doesn't provide the guarantee its name implies the moment there's more than one active writer (e.g. more than one uvicorn worker).

**Effort estimate:** Medium (about a day) to introduce Alembic with a baseline migration matching the current schema. Medium–large (3–5 days) if moving off SQLite to a real server-based DB (Postgres/MySQL) is in scope — needed if this is ever run with more than one process, which most production deployments would require for availability alone.

## 7. Secrets management

**Gap:** The only secret is `ANTHROPIC_API_KEY`, read via `python-dotenv`. Both `app/main.py` and `app/insights.py` call `load_dotenv(override=True)` — `override=True` means values in a local `.env` file win over whatever the real process environment already has set. That's backwards from what most deployment platforms expect (inject secrets via the platform's env, not a file), and it's a live footgun: if a `.env` file is accidentally present in a deployed environment (e.g. copied in by a container build step), it silently overrides a correctly-injected production secret with whatever's in that file. There's no secrets manager integration (Vault, AWS/GCP Secrets Manager, etc.), no rotation mechanism beyond "edit the file and restart," and no per-environment separation — nothing in the repo distinguishes a dev key from a prod key other than "whatever's in `.env` right now." On the positive side, `.env` is correctly listed in `.gitignore`, so it hasn't leaked into version control.

**Classification:** Blocking. `override=True` combined with no secrets-manager integration is a concrete risk of running with the wrong credential in production, silently.

**Effort estimate:** Small (a couple of hours) to drop `override=True` (or make it conditional on an explicit `ENV=development` flag) so real environment variables always win. Medium (1–3 days) for full integration with a secrets manager and a documented rotation procedure.

## 8. Tests and coverage

**Gap:** There are zero test files in the repository and no CI configuration of any kind. `python -m pytest -q` runs and reports "no tests ran" — `pytest` is installed but unused. `docs/ARCHITECTURE.md` describes an intended test setup (`tests/conftest.py` overriding `get_db` with an in-memory SQLite engine, `monkeypatch` for the FX call) that was never actually built. There is no coverage tooling and nothing gating merges.

**Classification:** Blocking. Shipping the race-safe approve/reject logic, the validation rules, and the insights fallback behavior to production with zero automated verification means every future change is a guess.

**Effort estimate:** Medium (2–3 days) for an initial suite covering the six endpoints, the `409`/`404` decision-race edge cases, validation boundaries, and the insights fallback path (mocking the Anthropic client), plus wiring a CI job to run it. Small ongoing cost to add a coverage threshold once the suite exists.

## 9. Deployment and health checks

**Gap:** There is no Dockerfile, no docker-compose file, no CI/CD pipeline, and no process-manager configuration (systemd unit, Procfile, etc.) anywhere in the repo — the only documented way to run this is `python -m uvicorn app.main:app --reload`, which is explicitly a dev-mode flag (auto-reload on file changes) that must not be used in any persistent deployment. There is no `/health` or `/ready` endpoint; the only routes that return `200` without hitting the database are FastAPI's own default `/docs` and `/openapi.json`, which say nothing about whether the DB file is reachable or writable. There's no graceful-shutdown handling and no documented rollback procedure.

**Classification:** Blocking. There is currently no repeatable way to build, deploy, or verify the health of this service outside a developer's own machine.

**Effort estimate:** Small (half a day to a day) for a Dockerfile plus a real health endpoint that does a trivial DB round-trip. Medium (2–4 days) for a full CI/CD pipeline, depending on the target platform.

## 10. Data privacy for expense data

**Gap:** `Expense` rows (`app/models.py`) store `submitted_by` (a free-text string — likely a name or email, i.e. PII) and free-text `description`/`category` fields, all in plaintext in a SQLite file with no encryption at rest, indefinitely, with no retention policy and no mechanism to export or delete a given person's data (no right-to-erasure support). Combined with the lack of auth (§1), any caller that can reach the API can read every other person's `submitted_by` and expense descriptions via `GET /expenses` — there's no row-level access control tying a caller to only their own submissions. On the LLM side: `app/insights.py`'s `_summarize_expenses` only sends `amount_base_minor`, `category`, and `status` to Anthropic — it does *not* send `description` or `submitted_by` — so the actual third-party exposure is narrower than it could be, but there's still no disclosure to users that any expense data leaves the system to a third-party model provider, and no reference to a data-processing agreement covering that transfer.

**Classification:** Blocking, given this stores real people's names/emails and spending data with no access control and no retention/erasure story. Note that the third-party LLM disclosure/consent question is partly a legal/policy decision, not purely an engineering one.

**Effort estimate:** Medium (2–3 days engineering) for retention/erasure endpoints and audit-log support once auth (§1) exists to identify "whose data is this." Encryption at rest may be effectively free if a move to a managed Postgres instance with disk encryption happens as part of §6, or medium effort if application-level field encryption is required instead. The third-party disclosure/consent and DPA work is a policy/legal effort whose timeline depends on the organization, not just engineering capacity.
