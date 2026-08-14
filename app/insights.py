"""Generate natural-language spending insights for a set of expenses via the Anthropic API."""

import json
import logging
import os

import anthropic
from dotenv import load_dotenv

load_dotenv(override=True)

logger = logging.getLogger(__name__)

MODEL = "claude-sonnet-4-6"
MAX_TOKENS = 200
SYSTEM_PROMPT = (
    "Respond with JSON only, no prose, no code fences. The JSON object must "
    'have exactly two keys: "summary" (a string) and "bullets" (an array of '
    "exactly three strings)."
)
FALLBACK_INSIGHT = {
    "summary": "Insights are unavailable right now. Please try again later.",
    "bullets": [],
}


def _summarize_expenses(expenses: list[dict]) -> str:
    """Build a compact text summary of expenses for the model prompt, amounts in INR."""
    lines = [
        f"- INR {e['amount_base_minor'] / 100:,.2f}, category={e['category']}, status={e['status']}"
        for e in expenses
    ]
    return "\n".join(lines)


def _strip_code_fence(text: str) -> str:
    """Strip a wrapping ```/```json code fence, in case the model adds one anyway."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.removeprefix("```json").removeprefix("```")
        stripped = stripped.removesuffix("```")
    return stripped.strip()


def _parse_insight(text: str) -> dict | None:
    """Parse and validate the model's JSON response, or return None if malformed."""
    try:
        data = json.loads(_strip_code_fence(text))
    except json.JSONDecodeError:
        return None

    if not isinstance(data, dict):
        return None
    summary = data.get("summary")
    bullets = data.get("bullets")
    if not isinstance(summary, str):
        return None
    if not isinstance(bullets, list) or len(bullets) != 3:
        return None
    if not all(isinstance(b, str) for b in bullets):
        return None
    return {"summary": summary, "bullets": bullets}


def _call_model(prompt: str, api_key: str) -> str | None:
    """Make one call to the Anthropic API and return the raw text, or None on failure."""
    try:
        client = anthropic.Anthropic(api_key=api_key)
        response = client.messages.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": prompt}],
        )
        for block in response.content:
            if block.type == "text":
                return block.text
        logger.error("Anthropic response contained no text block")
        return None
    except anthropic.APIError as exc:
        logger.error("Anthropic API error while generating insight: %s", exc)
        return None
    except Exception as exc:
        logger.error("Unexpected error while generating insight: %s", exc)
        return None


def generate_insight(expenses: list[dict]) -> dict:
    """Ask Claude for a structured insight object about a list of expenses.

    Each expense dict is expected to have amount_base_minor, category, and
    status keys. Returns a dict with a "summary" string and a "bullets" list
    of exactly three strings. Retries once if the model's response isn't
    valid JSON in that shape, then falls back to a safe default object.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        logger.error("ANTHROPIC_API_KEY is not set; cannot generate insights")
        return FALLBACK_INSIGHT

    summary = _summarize_expenses(expenses)
    prompt = (
        "Here is a summary of expenses (amount in INR, category, status):\n"
        f"{summary}\n\n"
        "Give a one-sentence overall summary and exactly three short bullet "
        "insights about this spending, expressed in INR."
    )

    for attempt in range(2):
        text = _call_model(prompt, api_key)
        if text is None:
            continue
        parsed = _parse_insight(text)
        if parsed is not None:
            return parsed
        logger.error(
            "Anthropic response was not valid JSON in the expected shape (attempt %d)",
            attempt + 1,
        )

    return FALLBACK_INSIGHT
