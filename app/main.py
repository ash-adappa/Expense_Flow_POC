"""FastAPI application entrypoint for ExpenseFlow."""

from dotenv import load_dotenv
from fastapi import FastAPI

load_dotenv(override=True)

from app.db import init_db
from app.routes import reports_router, router

app = FastAPI(title="ExpenseFlow", description="Expense submission and approval API")
app.include_router(router)
app.include_router(reports_router)


@app.on_event("startup")
def on_startup() -> None:
    """Create database tables if they don't already exist."""
    init_db()
