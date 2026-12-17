"""SQLite persistence for the dataset (stdlib sqlite3 only).

Rows map one-to-one to the frozen dataclasses in models.py: enums are stored as their values,
dates and datetimes as ISO strings, tuples as JSON text, booleans as 0/1. Settings live in a
single JSON row.

Approval requests, decisions and event reviews are append-only: this module only INSERTs them, and
triggers make any UPDATE or DELETE on those tables fail with sqlite3.IntegrityError.
"""
from __future__ import annotations

import dataclasses
import datetime
import enum
import json
import sqlite3
import types
import typing
from pathlib import Path

from .models import (ApprovalDecision, ApprovalRequest, CostCategory, Dataset, Event, EventReview, Guest,
                     Invitation, Organisation, Tier, TierPolicy)
from .settings import BankLimit, Settings, default_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS organisations (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL, city TEXT NOT NULL,
    federal_state TEXT NOT NULL, macro_region TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS guests (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, organisation_id TEXT NOT NULL,
    tier TEXT NOT NULL, macro_region TEXT NOT NULL, interests TEXT NOT NULL, limit_override REAL,
    is_securities_advisor INTEGER NOT NULL DEFAULT 0, holds_public_office INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, date TEXT NOT NULL, city TEXT NOT NULL,
    macro_region TEXT NOT NULL, host_organisation_id TEXT NOT NULL, topic TEXT NOT NULL,
    format TEXT NOT NULL, planned_invites INTEGER NOT NULL, fixed_costs_eur REAL NOT NULL,
    per_head_variable_eur REAL NOT NULL, gift_value_eur REAL NOT NULL, status TEXT NOT NULL,
    expected_attendance_rate REAL, actual_fixed_costs_eur REAL, actual_per_head_variable_eur REAL,
    settled_allocation_method TEXT, settled_count_individual_costs INTEGER,
    purpose TEXT NOT NULL DEFAULT 'training', created_by TEXT NOT NULL DEFAULT '',
    fixed_hospitality_eur REAL NOT NULL DEFAULT 0, fixed_side_program_eur REAL NOT NULL DEFAULT 0,
    per_head_side_program_eur REAL NOT NULL DEFAULT 0, actual_fixed_hospitality_eur REAL,
    actual_fixed_side_program_eur REAL, actual_per_head_side_program_eur REAL);
CREATE TABLE IF NOT EXISTS invitations (
    id TEXT PRIMARY KEY, event_id TEXT NOT NULL, guest_id TEXT NOT NULL, status TEXT NOT NULL,
    receives_gift INTEGER NOT NULL, planned_individual_eur REAL NOT NULL, actual_individual_eur REAL,
    source TEXT NOT NULL, strategic INTEGER NOT NULL, strategic_reason TEXT NOT NULL,
    light_at_invite TEXT, created_at TEXT, was_registered INTEGER NOT NULL, replaces_guest_id TEXT,
    status_before_checkin TEXT, policy_confirmed INTEGER,
    UNIQUE (event_id, guest_id));
CREATE TABLE IF NOT EXISTS approval_requests (
    id TEXT PRIMARY KEY, invitation_id TEXT NOT NULL, light TEXT NOT NULL, reason TEXT NOT NULL,
    requested_by TEXT NOT NULL, required_roles TEXT NOT NULL, created_at TEXT NOT NULL,
    event_id TEXT, guest_id TEXT);
CREATE TABLE IF NOT EXISTS approval_decisions (
    request_id TEXT NOT NULL, approver TEXT NOT NULL, approver_role TEXT NOT NULL,
    decision TEXT NOT NULL, decided_at TEXT NOT NULL,
    PRIMARY KEY (request_id, approver_role));
CREATE TABLE IF NOT EXISTS event_reviews (
    id TEXT PRIMARY KEY, event_id TEXT NOT NULL, reviewer TEXT NOT NULL, reviewer_role TEXT NOT NULL,
    decision TEXT NOT NULL, reason TEXT NOT NULL, decided_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT NOT NULL);
"""

SCHEMA_VERSION = 2
_APPEND_ONLY = ("approval_requests", "approval_decisions", "event_reviews")
TRIGGERS = "".join(
    f"""
CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table}
BEGIN SELECT RAISE(ABORT, 'Approval records are append-only: {op} is not allowed.'); END;"""
    for table in _APPEND_ONLY for op in ("UPDATE", "DELETE"))

_TABLES = {Organisation: "organisations", Guest: "guests", Event: "events", Invitation: "invitations",
           ApprovalRequest: "approval_requests", ApprovalDecision: "approval_decisions",
           EventReview: "event_reviews"}


class SchemaOutdatedError(RuntimeError):
    """The database file was made by an older version of the prototype."""


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (and create if needed) the database file and its schema.

    A file made before schema version 2 is refused, not migrated: it must be generated again.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)  # shared by Streamlit sessions
    has_requests = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'approval_requests'").fetchone()
    if has_requests and conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
        conn.close()
        raise SchemaOutdatedError(
            "This database was made by an older version of the prototype. Generate a fresh one: "
            f"python -m eventcomp.generator --db {path} --demo-dir demo --seed 42 --fresh")
    conn.executescript(SCHEMA + TRIGGERS)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return conn


# --- conversion between dataclasses and rows ---------------------------------------------------
def _encode(value):
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, tuple):
        return json.dumps(list(value))
    if isinstance(value, bool):
        return int(value)
    return value


def _decode(value, hint):
    if value is None:
        return None
    if isinstance(hint, types.UnionType) or typing.get_origin(hint) is typing.Union:
        (hint,) = [a for a in typing.get_args(hint) if a is not type(None)]
    if typing.get_origin(hint) is tuple:
        return tuple(json.loads(value))
    if hint is datetime.datetime:
        return datetime.datetime.fromisoformat(value)
    if hint is datetime.date:
        return datetime.date.fromisoformat(value)
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        return hint(value)
    if hint in (bool, int, float):
        return hint(value)
    return value


def _columns(cls) -> list[str]:
    return [f.name for f in dataclasses.fields(cls)]


def _insert_sql(cls, upsert: bool = False) -> str:
    cols = _columns(cls)
    sql = f"INSERT INTO {_TABLES[cls]} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    if upsert:
        # ON CONFLICT(id) DO UPDATE, not INSERT OR REPLACE: REPLACE would silently delete a
        # different row that collides on UNIQUE(event_id, guest_id).
        sql += f" ON CONFLICT(id) DO UPDATE SET {', '.join(f'{c} = excluded.{c}' for c in cols if c != 'id')}"
    return sql


def _row(obj) -> tuple:
    return tuple(_encode(getattr(obj, c)) for c in _columns(type(obj)))


def _load(conn: sqlite3.Connection, cls) -> list:
    hints = typing.get_type_hints(cls)
    cols = _columns(cls)
    rows = conn.execute(f"SELECT {', '.join(cols)} FROM {_TABLES[cls]} ORDER BY rowid").fetchall()
    return [cls(**{c: _decode(v, hints[c]) for c, v in zip(cols, row)}) for row in rows]


def _settings_json(s: Settings) -> str:
    special = ("tier_policies", "counted_categories", "bank_limits")
    data = {f.name: getattr(s, f.name) for f in dataclasses.fields(s) if f.name not in special}
    data["counted_categories"] = [c.value for c in s.counted_categories]
    data["bank_limits"] = [{"organisation_id": b.organisation_id, "tier": b.tier.value if b.tier else None,
                            "annual_limit_eur": b.annual_limit_eur} for b in s.bank_limits]
    data["tier_policies"] = [{"tier": p.tier.value, "annual_limit_eur": p.annual_limit_eur,
                              "tolerance_pct": p.tolerance_pct} for p in s.tier_policies.values()]
    return json.dumps(data)


def _settings_from_json(text: str) -> Settings:
    data = json.loads(text)
    policies = {Tier(p["tier"]): TierPolicy(Tier(p["tier"]), p["annual_limit_eur"], p["tolerance_pct"])
                for p in data.pop("tier_policies", [])} or default_settings().tier_policies
    if "counted_categories" in data:
        data["counted_categories"] = tuple(CostCategory(c) for c in data["counted_categories"])
    if "bank_limits" in data:
        data["bank_limits"] = tuple(BankLimit(b["organisation_id"], Tier(b["tier"]) if b["tier"] else None,
                                              b["annual_limit_eur"]) for b in data["bank_limits"])
    return Settings(tier_policies=policies, **data)


# --- public API --------------------------------------------------------------------------------
def save_dataset(conn: sqlite3.Connection, ds: Dataset) -> None:
    """Replace organisations, guests, events, invitations and settings with those of `ds`.

    Approval requests, decisions and event reviews are append-only, so they are inserted, never replaced or
    deleted: saving a request or decision that is already stored raises sqlite3.IntegrityError,
    except that records identical to stored ones are skipped. The generator saves into a new file.
    """
    with conn:
        for cls in (Organisation, Guest, Event, Invitation):
            conn.execute(f"DELETE FROM {_TABLES[cls]}")
        for cls, items in ((Organisation, ds.organisations), (Guest, ds.guests), (Event, ds.events),
                           (Invitation, ds.invitations)):
            conn.executemany(_insert_sql(cls), [_row(x) for x in items])
        stored_requests = set(_load(conn, ApprovalRequest))
        stored_decisions = set(_load(conn, ApprovalDecision))
        stored_reviews = set(_load(conn, EventReview))
        conn.executemany(_insert_sql(ApprovalRequest),
                         [_row(r) for r in ds.requests if r not in stored_requests])
        conn.executemany(_insert_sql(ApprovalDecision),
                         [_row(d) for d in ds.decisions if d not in stored_decisions])
        conn.executemany(_insert_sql(EventReview),
                         [_row(r) for r in ds.event_reviews if r not in stored_reviews])
        _write_settings(conn, ds.settings)


def load_dataset(conn: sqlite3.Connection) -> Dataset:
    row = conn.execute("SELECT data FROM settings WHERE id = 1").fetchone()
    settings = _settings_from_json(row[0]) if row else default_settings()
    return Dataset(_load(conn, Organisation), _load(conn, Guest), _load(conn, Event), _load(conn, Invitation),
                   _load(conn, ApprovalRequest), _load(conn, ApprovalDecision), settings,
                   _load(conn, EventReview))


def read_dataset(path: str | Path) -> Dataset:
    """Open the database file, load the dataset and close the connection again."""
    conn = connect(path)
    try:
        return load_dataset(conn)
    finally:
        conn.close()


def upsert_event(conn: sqlite3.Connection, e: Event) -> None:
    with conn:
        conn.execute(_insert_sql(Event, upsert=True), _row(e))


def upsert_invitations(conn: sqlite3.Connection, invs: list[Invitation]) -> None:
    """Insert or update by id. A new id for an existing (event, guest) pair raises IntegrityError."""
    with conn:
        conn.executemany(_insert_sql(Invitation, upsert=True), [_row(i) for i in invs])


def delete_invitations(conn: sqlite3.Connection, ids: list[str]) -> None:
    """Remove invitations by id (e.g. a walk-in no longer on a corrected check-in list). Approval
    records are never touched."""
    with conn:
        conn.executemany("DELETE FROM invitations WHERE id = ?", [(i,) for i in ids])


def _write_settings(conn: sqlite3.Connection, s: Settings) -> None:
    conn.execute("INSERT INTO settings (id, data) VALUES (1, ?) "
                 "ON CONFLICT(id) DO UPDATE SET data = excluded.data", (_settings_json(s),))


def save_settings(conn: sqlite3.Connection, s: Settings) -> None:
    with conn:
        _write_settings(conn, s)


def append_request(conn: sqlite3.Connection, r: ApprovalRequest) -> None:
    with conn:
        conn.execute(_insert_sql(ApprovalRequest), _row(r))


def append_event_review(conn: sqlite3.Connection, r: EventReview) -> None:
    with conn:
        conn.execute(_insert_sql(EventReview), _row(r))


def append_decision(conn: sqlite3.Connection, d: ApprovalDecision) -> None:
    with conn:
        conn.execute(_insert_sql(ApprovalDecision), _row(d))
