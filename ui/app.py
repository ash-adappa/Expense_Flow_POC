"""Streamlit UI for the ExpenseFlow API: submit expenses, list them, and generate spending insights."""

import os

import httpx
import streamlit as st

API_BASE = os.environ.get("API_BASE", "http://127.0.0.1:8000")

STATUS_LABELS = {
    "PENDING": "⏳ Pending",
    "APPROVED": "✅ Approved",
    "REJECTED": "❌ Rejected",
}

st.set_page_config(page_title="ExpenseFlow", page_icon="\U0001f4b8")
st.title("ExpenseFlow")
st.caption("Submit expenses, review submissions, and generate spending insights.")


def _request(method: str, path: str, **kwargs: object) -> httpx.Response | None:
    """Call the API and return the response, or show a friendly error and return None on failure."""
    try:
        return httpx.request(method, f"{API_BASE}{path}", timeout=10.0, **kwargs)
    except httpx.ConnectError:
        st.error(f"Could not connect to the ExpenseFlow API at {API_BASE}. Is it running?")
    except httpx.RequestError as exc:
        st.error(f"Request to the ExpenseFlow API failed: {exc}")
    return None


def _format_minor(amount_minor: int, currency: str) -> str:
    """Format an integer minor-unit amount as a two-decimal currency string, for display only."""
    symbol = "₹" if currency == "INR" else f"{currency} "
    return f"{symbol}{amount_minor / 100:,.2f}"


if "submitting" not in st.session_state:
    st.session_state.submitting = False
if "pending_expense" not in st.session_state:
    st.session_state.pending_expense = None
if "action_message" not in st.session_state:
    st.session_state.action_message = None

if st.session_state.action_message is not None:
    kind, text = st.session_state.action_message
    getattr(st, kind)(text)
    st.session_state.action_message = None

st.header("Submit an expense")
with st.form("submit_expense_form", clear_on_submit=True):
    submitted_by = st.text_input("Submitted by")
    amount = st.number_input("Amount", min_value=0.01, step=0.01, format="%.2f")
    currency = st.text_input("Currency", value="INR", max_chars=3)
    category = st.text_input("Category")
    description = st.text_input("Description")
    submit = st.form_submit_button("Submit expense", disabled=st.session_state.submitting)

if submit:
    st.session_state.submitting = True
    st.session_state.pending_expense = {
        "description": description,
        "category": category,
        "submitted_by": submitted_by,
        "original_amount_minor": round(amount * 100),
        "original_currency": currency,
    }
    st.rerun()

if st.session_state.submitting and st.session_state.pending_expense is not None:
    with st.spinner("Submitting expense..."):
        response = _request("POST", "/expenses", json=st.session_state.pending_expense)
    st.session_state.submitting = False
    st.session_state.pending_expense = None
    if response is not None:
        if response.status_code == 201:
            st.success("Expense submitted.")
        else:
            st.error(f"Could not submit expense ({response.status_code}): {response.text}")

st.header("Expenses")
expenses_response = _request("GET", "/expenses")
if expenses_response is not None:
    if expenses_response.status_code == 200:
        expenses = expenses_response.json()
        if expenses:
            widths = [1, 3, 2, 2, 2, 2, 2, 0.8, 0.8]
            headers = [
                "ID", "Description", "Category", "Submitted by",
                "Amount", "Amount (INR)", "Status", "", "",
            ]
            for col, text in zip(st.columns(widths), headers):
                if text:
                    col.markdown(f"**{text}**")

            for e in expenses:
                cols = st.columns(widths)
                cols[0].write(e["id"])
                cols[1].write(e["description"])
                cols[2].write(e["category"])
                cols[3].write(e["submitted_by"])
                cols[4].write(_format_minor(e["original_amount_minor"], e["original_currency"]))
                cols[5].write(_format_minor(e["base_amount_minor"], "INR"))
                cols[6].write(STATUS_LABELS.get(e["status"], e["status"]))
                if e["status"] == "PENDING":
                    if cols[7].button(
                        "✅", key=f"approve_{e['id']}", help=f"Approve expense {e['id']}",
                        use_container_width=True,
                    ):
                        decision = _request("POST", f"/expenses/{e['id']}/approve")
                        if decision is not None:
                            if decision.status_code == 200:
                                st.session_state.action_message = ("success", f"Expense {e['id']} approved.")
                            else:
                                st.session_state.action_message = (
                                    "error",
                                    f"Could not approve expense {e['id']} ({decision.status_code}): {decision.text}",
                                )
                        st.rerun()
                    if cols[8].button(
                        "❌", key=f"reject_{e['id']}", help=f"Reject expense {e['id']}",
                        use_container_width=True,
                    ):
                        decision = _request("POST", f"/expenses/{e['id']}/reject")
                        if decision is not None:
                            if decision.status_code == 200:
                                st.session_state.action_message = ("success", f"Expense {e['id']} rejected.")
                            else:
                                st.session_state.action_message = (
                                    "error",
                                    f"Could not reject expense {e['id']} ({decision.status_code}): {decision.text}",
                                )
                        st.rerun()
        else:
            st.info("No expenses yet.")
    else:
        st.error(f"Could not load expenses ({expenses_response.status_code}): {expenses_response.text}")

st.header("Insights")
if st.button("Generate insights"):
    insights_response = _request("GET", "/reports/insights")
    if insights_response is not None:
        if insights_response.status_code == 200:
            insight = insights_response.json().get("insight", {})
            st.subheader("Summary")
            st.write(insight.get("summary", ""))
            for bullet in insight.get("bullets", []):
                st.markdown(f"- {bullet}")
        else:
            st.error(f"Could not generate insights ({insights_response.status_code}): {insights_response.text}")
