# 1. Store money as integer minor units

## Status

Accepted.

## Context

ExpenseFlow stores and manipulates monetary amounts: the amount an employee submits (`original_amount_minor`), the FX rate applied at submission time (`fx_rate`), and the resulting base-currency amount (`base_amount_minor`). These values are written once at submission and read repeatedly for display and (eventually) FX-conversion math — they need to round-trip exactly, since an amount that drifts by even a paisa on read is a correctness bug an approver could reasonably notice and distrust.

Floating-point binary types (Python `float`, SQL `FLOAT`/`REAL`) cannot represent most decimal fractions exactly (e.g. `0.1 + 0.2 != 0.3` in IEEE-754 double precision). For a ledger of amounts that get summed, compared, and displayed back to users, that's not a rounding curiosity — it's a source of silent, compounding discrepancies.

## Decision

Store every monetary amount as an `int` in the smallest unit of its currency (paise for INR, cents for USD, etc.), never as a `float`. `original_amount_minor` and `base_amount_minor` are plain SQLite `INTEGER` columns. The one value that isn't an integer count of minor units — the FX rate itself, a ratio rather than an amount — is stored as `NUMERIC(18, 8)` (Python `Decimal`), for the same reason: exact decimal arithmetic, no binary-float rounding.

Conversion arithmetic (once implemented) is expected to go through `Decimal`, not `float`, and be quantized back to an integer minor-unit amount before storage — never through a `float` intermediate at any step.

## Alternatives considered

**`float`/`REAL` amounts.** Rejected outright. Binary floating point cannot exactly represent common decimal fractions, so `amount_minor / 100` style arithmetic accumulates representation error. This is unacceptable for a ledger that approvers and auditors need to trust bit-for-bit.

**`DECIMAL`/`NUMERIC` column for the amount itself (major units, e.g. `1500.00`), instead of an integer minor-unit count.** This avoids the float problem too, and is a legitimate alternative. It was rejected here because it still needs a scale (2 decimal places for INR/USD, but not every currency uses 2 — JPY uses 0, some currencies use 3), so the "decimal places" question doesn't go away, it just moves from "how many minor units per major unit" to "what scale does this `NUMERIC` column need," and SQLite's `NUMERIC` is stored as text/real under the hood with less predictable arithmetic behavior across drivers than a plain integer. Integers are also cheaper to index, compare, and sum correctly in SQL without a driver-specific decimal type.

**Strings (e.g. `"1500.00"`).** Rejected — pushes parsing and arithmetic responsibility onto every caller, with no enforcement that the string is even numeric.

## Consequences

**Positive:**
- Arithmetic on amounts (sums, comparisons, equality) is exact integer arithmetic in both Python and SQL — no epsilon comparisons, no representation-error bugs.
- The type system (SQLAlchemy `Mapped[int]`, pydantic `int` fields) rejects non-integer input at the API boundary for free — `original_amount_minor` can't arrive as `"15.5"` and silently misbehave.
- Storage and comparisons are simple 64-bit integers, cheap to index and cheap to reason about.

**Negative / things to watch:**
- Every boundary that displays money to a human (the Streamlit UI, any future client, log lines) must remember to divide by 100 (or the correct minor-unit factor for the currency) and format it — this repo currently hardcodes a `/ 100` in two places (`ui/app.py`, `app/insights.py`) on the assumption of a 2-decimal-place currency. This is a real gap for currencies with a different number of minor-unit digits (JPY = 0, some currencies = 3) if this PoC ever supports a base currency other than INR.
- API clients must submit `original_amount_minor` pre-multiplied (e.g. ₹15.00 as `1500`, not `15.00` or `15`) — this is a manual, error-prone step at every integration point unless a client-side helper does it consistently. `ui/app.py` does this conversion (`round(amount * 100)`) from a decimal `st.number_input`.
- The FX rate is deliberately *not* an integer minor-unit value (it's a ratio, not an amount), so this decision doesn't uniformly apply to every numeric column in the schema — readers of the schema need to know which convention applies to which column.
