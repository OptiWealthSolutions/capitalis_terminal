"""
Persistence for the decision engine: mandates, qualitative reports, revenue geography, tranche
execution state, committed plan journal, agent API keys.
Dev: SQLite at data/decision_v2.db. Prod: PostgreSQL via DATABASE_URL.
Every query is scoped by user_id.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from .database import db_context

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "decision_v2.db"

_DDL = """
CREATE TABLE IF NOT EXISTS decision_mandates (
    user_id            TEXT NOT NULL,
    portfolio_id       TEXT NOT NULL,
    portfolio_kind     TEXT NOT NULL,
    payload            TEXT NOT NULL,
    last_risky_target  REAL,
    last_committed_at  TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    PRIMARY KEY (user_id, portfolio_id)
);
CREATE TABLE IF NOT EXISTS qual_reports (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    ticker      TEXT NOT NULL,
    as_of       TEXT NOT NULL,
    provider    TEXT,
    model       TEXT,
    composite   REAL,
    accepted    INTEGER NOT NULL DEFAULT 0,
    veto        INTEGER NOT NULL DEFAULT 0,
    assessment  TEXT NOT NULL,
    payload     TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qual_reports_user_ticker ON qual_reports (user_id, ticker, created_at);
CREATE TABLE IF NOT EXISTS execution_plans (
    user_id             TEXT NOT NULL,
    portfolio_id        TEXT NOT NULL,
    ticker              TEXT NOT NULL,
    started_at          TEXT NOT NULL,
    anchor_price_local  REAL NOT NULL,
    total_shares        REAL NOT NULL,
    n_tranches          INTEGER NOT NULL,
    status              TEXT NOT NULL DEFAULT 'active',
    updated_at          TEXT NOT NULL,
    PRIMARY KEY (user_id, portfolio_id, ticker)
);
CREATE TABLE IF NOT EXISTS plan_journal (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    portfolio_id  TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    payload       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plan_journal_user ON plan_journal (user_id, portfolio_id, created_at);
CREATE TABLE IF NOT EXISTS revenue_geography (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    ticker        TEXT NOT NULL,
    fiscal_year   INTEGER NOT NULL,
    payload       TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_revenue_geo_user_ticker ON revenue_geography (user_id, ticker, fiscal_year, created_at);
CREATE TABLE IF NOT EXISTS agent_keys (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    name          TEXT NOT NULL,
    key_hash      TEXT NOT NULL UNIQUE,
    prefix        TEXT NOT NULL,
    scopes        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    last_used_at  TEXT,
    revoked_at    TEXT
)
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_decision_db() -> None:
    with db_context(DB_PATH) as conn:
        conn.executescript(_DDL)


# ---------------------------------------------------------------------------
# Mandates
# ---------------------------------------------------------------------------

def list_mandates(user_id: str) -> list[dict[str, Any]]:
    with db_context(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT * FROM decision_mandates WHERE user_id = ? ORDER BY updated_at DESC", (user_id,)
        ).fetchall()
    return [_mandate_row(r) for r in rows]


def get_mandate(user_id: str, portfolio_id: str) -> dict[str, Any] | None:
    with db_context(DB_PATH) as conn:
        row = conn.execute(
            "SELECT * FROM decision_mandates WHERE user_id = ? AND portfolio_id = ?", (user_id, portfolio_id)
        ).fetchone()
    return _mandate_row(row) if row else None


def _mandate_row(r: Any) -> dict[str, Any]:
    return {
        "portfolio_id": r["portfolio_id"],
        "portfolio_kind": r["portfolio_kind"],
        "mandate": json.loads(r["payload"]),
        "last_risky_target": r["last_risky_target"],
        "last_committed_at": r["last_committed_at"],
        "updated_at": r["updated_at"],
    }


def upsert_mandate(user_id: str, portfolio_id: str, portfolio_kind: str, payload: dict[str, Any]) -> None:
    now = _now()
    with db_context(DB_PATH) as conn:
        conn.execute(
            """INSERT INTO decision_mandates (user_id, portfolio_id, portfolio_kind, payload, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id, portfolio_id) DO UPDATE SET
                   portfolio_kind = excluded.portfolio_kind,
                   payload        = excluded.payload,
                   updated_at     = excluded.updated_at""",
            (user_id, portfolio_id, portfolio_kind, json.dumps(payload), now, now),
        )


def delete_mandate(user_id: str, portfolio_id: str) -> bool:
    with db_context(DB_PATH) as conn:
        cur = conn.execute(
            "DELETE FROM decision_mandates WHERE user_id = ? AND portfolio_id = ?", (user_id, portfolio_id)
        )
        conn.execute(
            "DELETE FROM execution_plans WHERE user_id = ? AND portfolio_id = ?", (user_id, portfolio_id)
        )
        return (cur.rowcount or 0) > 0


def set_last_risky_target(user_id: str, portfolio_id: str, risky_target: float) -> None:
    with db_context(DB_PATH) as conn:
        conn.execute(
            """UPDATE decision_mandates SET last_risky_target = ?, last_committed_at = ?
               WHERE user_id = ? AND portfolio_id = ?""",
            (risky_target, _now(), user_id, portfolio_id),
        )


# ---------------------------------------------------------------------------
# Qualitative reports
# ---------------------------------------------------------------------------

def insert_qual_report(
    user_id: str,
    ticker: str,
    as_of: date,
    provider: str | None,
    model: str | None,
    composite: float | None,
    accepted: bool,
    veto: bool,
    assessment: dict[str, Any],
    payload: dict[str, Any],
) -> str:
    rid = str(uuid.uuid4())
    with db_context(DB_PATH) as conn:
        conn.execute(
            """INSERT INTO qual_reports
               (id, user_id, ticker, as_of, provider, model, composite, accepted, veto, assessment, payload, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (rid, user_id, ticker.upper(), as_of.isoformat(), provider, model, composite,
             int(accepted), int(veto), json.dumps(assessment), json.dumps(payload, default=str), _now()),
        )
    return rid


def _qual_row(r: Any, with_payload: bool) -> dict[str, Any]:
    out = {
        "id": r["id"],
        "ticker": r["ticker"],
        "as_of": r["as_of"],
        "provider": r["provider"],
        "model": r["model"],
        "composite": r["composite"],
        "accepted": bool(r["accepted"]),
        "veto": bool(r["veto"]),
        "assessment": json.loads(r["assessment"]),
        "created_at": r["created_at"],
    }
    if with_payload:
        out["report"] = json.loads(r["payload"])
    return out


def latest_qual_reports(user_id: str, tickers: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Latest report per ticker (with payload) for the user."""
    params: list[Any] = [user_id]
    sql = "SELECT * FROM qual_reports WHERE user_id = ?"
    if tickers:
        sql += f" AND ticker IN ({','.join('?' * len(tickers))})"
        params += [t.upper() for t in tickers]
    sql += " ORDER BY created_at DESC"
    with db_context(DB_PATH) as conn:
        rows = conn.execute(sql, params).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["ticker"] not in out:
            out[r["ticker"]] = _qual_row(r, with_payload=True)
    return out


def list_qual_reports(user_id: str, limit: int = 200) -> list[dict[str, Any]]:
    with db_context(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT * FROM qual_reports WHERE user_id = ? ORDER BY created_at DESC LIMIT ?", (user_id, limit)
        ).fetchall()
    return [_qual_row(r, with_payload=False) for r in rows]


# ---------------------------------------------------------------------------
# Revenue by geography (one row per submission; latest fiscal year wins)
# ---------------------------------------------------------------------------

def insert_revenue_geography(user_id: str, ticker: str, fiscal_year: int, payload: dict[str, Any]) -> str:
    rid = str(uuid.uuid4())
    with db_context(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO revenue_geography (id, user_id, ticker, fiscal_year, payload, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (rid, user_id, ticker.upper(), int(fiscal_year), json.dumps(payload, default=str), _now()),
        )
    return rid


def latest_revenue_geography(user_id: str, tickers: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Latest fiscal year (then latest submission) per ticker."""
    params: list[Any] = [user_id]
    sql = "SELECT * FROM revenue_geography WHERE user_id = ?"
    if tickers:
        sql += f" AND ticker IN ({','.join('?' * len(tickers))})"
        params += [t.upper() for t in tickers]
    sql += " ORDER BY fiscal_year DESC, created_at DESC"
    with db_context(DB_PATH) as conn:
        rows = conn.execute(sql, params).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["ticker"] not in out:
            out[r["ticker"]] = {**json.loads(r["payload"]), "id": r["id"], "created_at": r["created_at"]}
    return out


# ---------------------------------------------------------------------------
# Execution state (tranche time-stop anchor)
# ---------------------------------------------------------------------------

def active_execution_plans(user_id: str, portfolio_id: str) -> dict[str, dict[str, Any]]:
    with db_context(DB_PATH) as conn:
        rows = conn.execute(
            """SELECT ticker, started_at, anchor_price_local, total_shares, n_tranches FROM execution_plans
               WHERE user_id = ? AND portfolio_id = ? AND status = 'active'""",
            (user_id, portfolio_id),
        ).fetchall()
    return {r["ticker"]: dict(r) for r in rows}


def commit_execution_plans(user_id: str, portfolio_id: str, buys: list[dict[str, Any]], active_tickers: set[str]) -> None:
    """Opens plans for new buys, keeps running ones, closes plans no longer required."""
    now = _now()
    with db_context(DB_PATH) as conn:
        for b in buys:
            conn.execute(
                """INSERT INTO execution_plans
                   (user_id, portfolio_id, ticker, started_at, anchor_price_local, total_shares, n_tranches, status, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)
                   ON CONFLICT(user_id, portfolio_id, ticker) DO UPDATE SET
                       started_at = CASE WHEN execution_plans.status = 'active'
                                         THEN execution_plans.started_at ELSE excluded.started_at END,
                       anchor_price_local = CASE WHEN execution_plans.status = 'active'
                                         THEN execution_plans.anchor_price_local ELSE excluded.anchor_price_local END,
                       total_shares = excluded.total_shares,
                       n_tranches   = excluded.n_tranches,
                       status       = 'active',
                       updated_at   = excluded.updated_at""",
                (user_id, portfolio_id, b["ticker"], b["started_at"], b["anchor_price_local"],
                 b["total_shares"], b["n_tranches"], now),
            )
        rows = conn.execute(
            "SELECT ticker FROM execution_plans WHERE user_id = ? AND portfolio_id = ? AND status = 'active'",
            (user_id, portfolio_id),
        ).fetchall()
        for r in rows:
            if r["ticker"] not in active_tickers:
                conn.execute(
                    """UPDATE execution_plans SET status = 'closed', updated_at = ?
                       WHERE user_id = ? AND portfolio_id = ? AND ticker = ?""",
                    (now, user_id, portfolio_id, r["ticker"]),
                )


def journal_plan(user_id: str, portfolio_id: str, payload: dict[str, Any]) -> str:
    jid = str(uuid.uuid4())
    with db_context(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO plan_journal (id, user_id, portfolio_id, created_at, payload) VALUES (?, ?, ?, ?, ?)",
            (jid, user_id, portfolio_id, _now(), json.dumps(payload, default=str)),
        )
    return jid


def list_journal(user_id: str, portfolio_id: str, limit: int = 24) -> list[dict[str, Any]]:
    with db_context(DB_PATH) as conn:
        rows = conn.execute(
            """SELECT id, created_at, payload FROM plan_journal
               WHERE user_id = ? AND portfolio_id = ? ORDER BY created_at DESC LIMIT ?""",
            (user_id, portfolio_id, limit),
        ).fetchall()
    out = []
    for r in rows:
        p = json.loads(r["payload"])
        out.append({"id": r["id"], "created_at": r["created_at"], "summary": p.get("summary"),
                    "risk": p.get("risk"), "orders": p.get("orders", []),
                    "research_queue": p.get("research_queue", [])})
    return out


# ---------------------------------------------------------------------------
# Agent API keys (MCP / Gemini CLI). Only the SHA-256 hash is stored.
# ---------------------------------------------------------------------------

AGENT_SCOPES = ("read", "research:write")


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def create_agent_key(user_id: str, name: str, scopes: list[str]) -> dict[str, Any]:
    raw = "cap_" + secrets.token_urlsafe(32)
    kid = str(uuid.uuid4())
    now = _now()
    with db_context(DB_PATH) as conn:
        conn.execute(
            """INSERT INTO agent_keys (id, user_id, name, key_hash, prefix, scopes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (kid, user_id, name, _hash_key(raw), raw[:10], json.dumps(scopes), now),
        )
    return {"id": kid, "name": name, "prefix": raw[:10], "scopes": scopes, "created_at": now, "key": raw}


def resolve_agent_key(raw: str) -> dict[str, Any] | None:
    with db_context(DB_PATH) as conn:
        row = conn.execute(
            "SELECT id, user_id, scopes FROM agent_keys WHERE key_hash = ? AND revoked_at IS NULL",
            (_hash_key(raw),),
        ).fetchone()
        if not row:
            return None
        conn.execute("UPDATE agent_keys SET last_used_at = ? WHERE id = ?", (_now(), row["id"]))
    return {"id": row["id"], "user_id": row["user_id"], "scopes": json.loads(row["scopes"])}


def list_agent_keys(user_id: str) -> list[dict[str, Any]]:
    with db_context(DB_PATH) as conn:
        rows = conn.execute(
            """SELECT id, name, prefix, scopes, created_at, last_used_at, revoked_at FROM agent_keys
               WHERE user_id = ? ORDER BY created_at DESC""",
            (user_id,),
        ).fetchall()
    return [{**dict(r), "scopes": json.loads(r["scopes"])} for r in rows]


def revoke_agent_key(user_id: str, key_id: str) -> bool:
    with db_context(DB_PATH) as conn:
        cur = conn.execute(
            "UPDATE agent_keys SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (_now(), key_id, user_id),
        )
        return (cur.rowcount or 0) > 0
