# ExpenseFlow

A small expense submission and approval API. Proof of concept, not production.

One user journey: submit an expense, have it normalised to a base currency, and approve or reject it. A Streamlit UI and an insights endpoint (natural-language spending summaries via the Anthropic API) sit on top of the core API.

> **Current state note:** FX conversion is not yet wired up. `POST /expenses` always uses `fx_rate = 1` and treats `base_amount_minor` as equal to the submitted amount, regardless of `original_currency`. See the `TODO` in `app/routes.py`.

## What it does

- Submit an expense with an amount, currency, category, description, and submitter.
- List and fetch expenses, optionally filtered by status and/or category.
- Approve or reject a pending expense (one-way transitions, race-safe — a `PENDING` expense can only be decided once).
- Generate a short natural-language summary of spending across all expenses, via Claude.
- A Streamlit UI (`ui/app.py`) for submitting expenses, reviewing/deciding on them, and triggering insights, backed entirely by the HTTP API.

## Stack

- Python (developed against 3.10; targets 3.12)
- FastAPI + Uvicorn
- SQLAlchemy ORM on SQLite (`expenseflow.db`)
- pydantic v2 request/response models
- `anthropic` SDK for the insights endpoint
- Streamlit for the UI (`ui/app.py`)
- pytest (no test suite exists yet)

Money is stored as integer minor units (paise/cents), never float. Base currency is INR.

## Setup on Windows

From the project root, in PowerShell or cmd:

```powershell
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install fastapi uvicorn sqlalchemy httpx pydantic python-dotenv pytest anthropic streamlit
```

There is no `requirements.txt` in the repo yet — the package list above matches what's actually imported by `app/` and `ui/`. If you add or change dependencies, tell the project owner first (see `CLAUDE.md`).

On macOS/Linux, replace the activate line with:

```bash
source .venv/bin/activate
```

## Configure `.env`

Create a `.env` file in the project root (never commit it — it's already in `.gitignore`):

```
ANTHROPIC_API_KEY=sk-ant-...
```

This is the only environment variable the app reads. It's required for `GET /reports/insights` to return real output; without it, that endpoint logs an error and returns a fixed fallback message instead of failing.

## Run the server

```bash
python -m uvicorn app.main:app --reload
```

This creates `expenseflow.db` and its tables on startup if they don't already exist. The API is then available at `http://127.0.0.1:8000` (interactive docs at `/docs`).

## Run the UI

In a separate terminal, with the same venv active:

```bash
streamlit run ui/app.py
```

The UI talks to the API at `http://127.0.0.1:8000` by default; override with the `API_BASE` environment variable if the API runs elsewhere.

## Run the tests

```bash
python -m pytest -q
```

There are currently no test files in the repo, so this exits with "no tests ran."

## Endpoint reference

All amounts are integers in minor units (e.g. `150000` = ₹1,500.00). All request/response bodies are JSON.

### `POST /expenses`

Submit a new expense in its original currency.

**Request body:**

| Field | Type | Constraints |
|---|---|---|
| `description` | string | 1–255 chars |
| `category` | string | 1–100 chars |
| `submitted_by` | string | 1–255 chars |
| `original_amount_minor` | integer | must be > 0 |
| `original_currency` | string | exactly 3 alphabetic chars; normalised to uppercase |

**Responses:**
- `201 Created` — the created expense (see `ExpenseOut` shape below), with `status: "PENDING"`.
- `422 Unprocessable Entity` — validation error (e.g. non-positive amount, bad currency code, missing field).

### `GET /expenses`

List expenses.

**Query parameters (both optional):**
- `status` — one of `PENDING`, `APPROVED`, `REJECTED`
- `category` — exact string match

**Response:** `200 OK` — a JSON array of expenses (`ExpenseOut[]`), unfiltered fields simply omitted from filtering.

### `GET /expenses/{expense_id}`

Fetch a single expense by id.

**Responses:**
- `200 OK` — the expense (`ExpenseOut`).
- `404 Not Found` — no expense with that id.

### `POST /expenses/{expense_id}/approve`

Approve a pending expense.

**Responses:**
- `200 OK` — the expense with `status: "APPROVED"` and `decided_at` set.
- `404 Not Found` — no expense with that id.
- `409 Conflict` — the expense is not `PENDING` (already approved or rejected).

### `POST /expenses/{expense_id}/reject`

Reject a pending expense. Same semantics as approve, above, but sets `status: "REJECTED"`.

**Responses:**
- `200 OK` — the expense with `status: "REJECTED"` and `decided_at` set.
- `404 Not Found` — no expense with that id.
- `409 Conflict` — the expense is not `PENDING`.

### `GET /reports/insights`

Generate a natural-language spending summary across **all** expenses (no filtering).

**Response:** `200 OK`

```json
{
  "insight": {
    "summary": "One-sentence overall summary.",
    "bullets": ["Insight one.", "Insight two.", "Insight three."]
  }
}
```

If `ANTHROPIC_API_KEY` is missing, or the model call fails, or the model's response can't be parsed into this shape after one retry, `insight` falls back to:

```json
{
  "summary": "Insights are unavailable right now. Please try again later.",
  "bullets": []
}
```

### `ExpenseOut` shape

Returned by all endpoints above except insights:

```json
{
  "id": 1,
  "description": "Team lunch",
  "category": "Meals",
  "submitted_by": "jane@example.com",
  "original_amount_minor": 150000,
  "original_currency": "USD",
  "base_amount_minor": 150000,
  "fx_rate": "1",
  "status": "PENDING",
  "submitted_at": "2026-08-14T09:30:00",
  "decided_at": null
}
```

`fx_rate` is serialized as a string (it's stored as a `Decimal`), to avoid float round-tripping. As noted above, `base_amount_minor` currently always equals `original_amount_minor` and `fx_rate` is always `"1"`, regardless of `original_currency` — real currency conversion isn't implemented yet.
