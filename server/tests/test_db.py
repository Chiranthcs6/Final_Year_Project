"""Tests for additive schema reconciliation (dev SQLite migrations-lite)."""

from __future__ import annotations

from sqlalchemy import create_engine, inspect
from src.database import _sync_reconcile


def test_reconcile_adds_missing_columns():
    # Simulate an OLD users table created before new columns existed.
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
        _sync_reconcile(conn)
        columns = {col["name"] for col in inspect(conn).get_columns("users")}

    # The newly-added column (and the other model columns) are reconciled in.
    assert "must_change_password" in columns
    assert {"hashed_password", "role", "is_active", "created_at"} <= columns
