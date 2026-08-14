# ExpenseFlow Architecture

PoC scope: one user journey — submit an expense, convert it to base currency (INR), approve or reject it. No auth, no multi-currency base, no migrations framework.

## 1. Database schema — `expenses` table

| Column | Type | Why it exists |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Stable id for lookup, approve, and reject targets. |
| `description` | `VARCHAR(255) NOT NULL` | Free-text context an approver needs to make a decision — a bare amount+currency isn't enough. |
| `original_amount_minor` | `INTEGER NOT NULL, CHECK (original_amount_minor > 0)` | The exact amount submitted, in minor units of `original_currency`, stored as int per the never-float rule. Kept distinct from the base amount so the original submission survives verbatim for audit/dispute. |
| `original_currency` | `CHAR(3) NOT NULL` | ISO-4217 code of what was submitted; needed to know what to convert from and to redisplay the original figure later. |
| `base_amount_minor` | `INTEGER NOT NULL` | The INR-normalised value computed at submission time (brief: "normalised to base on write"). Persisted rather than recomputed on read so it can't drift if rates change later. |
| `fx_rate` | `NUMERIC(18,8) NOT NULL` (SQLAlchemy `Numeric`, stored as `TEXT` by SQLite) | The exact rate used for *this* conversion, frozen at write time — without it, `base_amount_minor` is unauditable once rates move. Not a float column on purpose: this column exists specifically to preserve decimal precision. |
| `status` | `VARCHAR(10) NOT NULL DEFAULT 'PENDING'` (enum: `PENDING`/`APPROVED`/`REJECTED`) | Drives the approval state machine. A fixed enum (not a bool) keeps both terminal states distinguishable. |
| `submitted_at` | `DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP` | Audit trail and default ordering for `GET /expenses`. |
| `decided_at` | `DATETIME NULL` | Set only on approve/reject; `NULL` doubles as a cheap "still pending" check. |

Deliberately omitted:
- `base_currency` column — brief fixes it to INR, so it's a constant in code (`BASE_CURRENCY = "INR"`), not a redundant column on every row.
- Any `submitter_id` / `approver_id` / user table — no auth or user model in the brief.

Table creation: `Base.metadata.create_all(bind=engine)` at startup — no Alembic, per PoC scope.

## 2. Endpoints

Conversion is a side effect of `POST /expenses`, not its own endpoint — the brief says normalization happens "on write."

| # | Method & path | Request | Response | Status codes |
|---|---|---|---|---|
| 1 | `POST /expenses` | `{description: str, amount_minor: int (>0), currency: str}` | Full expense object, `status: "PENDING"` | `201` · `422` invalid input · `502` FX provider unreachable |
| 2 | `GET /expenses` (optional `?status=` filter) | — | `[<expense>, ...]` | `200` |
| 3 | `GET /expenses/{id}` | — | `<expense>` | `200` · `404` |
| 4 | `POST /expenses/{id}/approve` | — | `<expense>`, `status: "APPROVED"` | `200` · `404` · `409` already decided |
| 5 | `POST /expenses/{id}/reject` | — | `<expense>`, `status: "REJECTED"` | `200` · `404` · `409` already decided |

Expense object shape:

```json
{
  "id": 1,
  "description": "string",
  "original_amount_minor": 0,
  "original_currency": "USD",
  "base_amount_minor": 0,
  "base_currency": "INR",
  "fx_rate": "83.12000000",
  "status": "PENDING",
  "submitted_at": "2026-08-11T00:00:00",
  "decided_at": null
}
```

`fx_rate` is serialized as a **string**, not a JSON number — round-tripping through IEEE-754 doubles client-side would reintroduce the exact float-precision problem the column was designed to avoid.

Two dedicated action endpoints rather than `PATCH /expenses/{id}` with a status field: each endpoint only knows how to perform one legal transition, so a client can never set an arbitrary or backward status.

`GET /expenses` and `GET /expenses/{id}` are included even though not literally named in the brief's three-verb journey, because approve/reject need a discovery path to operate on.

## 3. File layout

- **`app/db.py`** — `create_engine("sqlite:///./expenseflow.db", connect_args={"check_same_thread": False})`, `SessionLocal`, `Base`, and the `get_db()` dependency.
- **`app/models.py`** — the single `Expense` ORM model. No business logic.
- **`app/schemas.py`** — pydantic v2 `ExpenseCreate`/`ExpenseOut`, plus `BASE_CURRENCY = "INR"`.
- **`app/fx.py`** *(new — agreed deviation from the 5-file convention)* — one function, `fetch_fx_rate(base: str, quote: str) -> Decimal`, calling exchangerate.host via httpx with a short timeout (~5s). Isolating it here keeps the external network call out of the route handlers and makes it trivial to `monkeypatch` in tests.
- **`app/routes.py`** — the 5 route handlers, each with a docstring. Thin orchestration only: validate → call `fetch_fx_rate` (skip it entirely when `currency == "INR"`) → compute `base_amount_minor` → single DB write → return `ExpenseOut`.
- **`app/main.py`** — `load_dotenv()` first, then `FastAPI()`, `include_router`, and a startup hook calling `create_all`. Run via `python -m uvicorn app.main:app`.

**exchangerate.host specifics:** no API key required, so nothing needs a secret env var — but the base URL should still come from an env var (`FX_API_URL`, defaulted in code) rather than a hardcoded literal, so it can be swapped/mocked via environment without touching code.

**Tests** (`tests/conftest.py`, `tests/test_expenses.py`): override `get_db` with an in-memory SQLite engine (`StaticPool`) so the real `expenseflow.db` is never touched; `monkeypatch.setattr("app.fx.fetch_fx_rate", fake)` so tests never hit exchangerate.host. `TestClient` for endpoint tests. No new test dependencies needed.

## 4. Edge-case decisions

**1. FX API failure or timeout during submission.** Order of operations in `POST /expenses`: validate → fetch rate → compute `base_amount_minor` → single `INSERT`. If `fetch_fx_rate` raises (timeout, non-2xx, connection error), the handler returns `502` and no row is ever written — no orphan/partial record to clean up. When `original_currency == "INR"`, skip the network call entirely (`fx_rate = Decimal("1")`), which also removes the most common case from ever depending on the external API.

**2. Float precision converting to integer minor units.** `amount × fx_rate` is essentially never an exact integer. Parse the FX response directly into `Decimal` (never through `float()`), multiply, `.quantize(Decimal("1"), rounding=ROUND_HALF_UP)`, then cast to `int`. This makes the stored `base_amount_minor` reproducible from `original_amount_minor` + `fx_rate` alone — auditable after the fact.

**3. Double approval / race conditions on status transitions.** Enforce `PENDING → APPROVED` / `PENDING → REJECTED` as the only legal transitions using a single conditional `UPDATE ... WHERE id = :id AND status = 'PENDING'`, not a read-then-write pair — the latter has a TOCTOU race where two concurrent `/approve` calls both pass a Python-side check before either commits. `rowcount == 0` means either not found (`404`) or already decided (`409`); a follow-up `SELECT` disambiguates which.
