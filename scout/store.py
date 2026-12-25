"""SQLite store: every outside call (raw response = evidence; credits, tokens and dollars = cost ledger), runs,
facts, and every choice the agent step makes."""
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    started_at REAL NOT NULL,
    finished_at REAL,
    settings_json TEXT NOT NULL
);
-- One row per distinct request. A repeat within cache_days is answered from here, free.
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_json TEXT NOT NULL,
    status TEXT NOT NULL,          -- FOUND | NOT_FOUND | UNAVAILABLE | ERROR | SKIPPED_BUDGET
    http_status INTEGER,
    response_text TEXT,
    error TEXT,
    credits REAL NOT NULL DEFAULT 0,  -- Crustdata credits
    tokens_in INTEGER NOT NULL DEFAULT 0,   -- Claude calls: input and output tokens, and their cost in US dollars
    tokens_out INTEGER NOT NULL DEFAULT 0,
    usd REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    retrieved_at TEXT NOT NULL,
    retrieved_ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS calls_key ON calls(request_key, retrieved_ts);
-- A fact is a value read from a stored response: a JSON field path, or a verbatim passage.
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    subject TEXT NOT NULL,         -- person:<id> or job:<id>
    claim TEXT NOT NULL,
    value_json TEXT NOT NULL,
    source_url TEXT NOT NULL,
    locator TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    call_id INTEGER NOT NULL
);
-- The agent step: one row per choice Claude made (a tool and its input, why, and what happened).
CREATE TABLE IF NOT EXISTS agent_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    step INTEGER NOT NULL,
    tool TEXT NOT NULL,
    input_json TEXT NOT NULL,
    why TEXT,
    outcome TEXT,
    call_id INTEGER,
    at TEXT NOT NULL
);
"""
NEW_CALL_COLUMNS = {"tokens_in": "INTEGER NOT NULL DEFAULT 0", "tokens_out": "INTEGER NOT NULL DEFAULT 0",
                    "usd": "REAL NOT NULL DEFAULT 0"}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else ROOT / "data" / "scout.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        # A scout loses nothing important if the last write is lost in a power cut, so skip the per-write disk
        # flush (it made a run several times slower). The database still cannot be corrupted (WAL mode).
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        have = {r["name"] for r in self.db.execute("PRAGMA table_info(calls)")}
        for col, decl in NEW_CALL_COLUMNS.items():         # databases made before Claude was added
            if col not in have:
                self.db.execute(f"ALTER TABLE calls ADD COLUMN {col} {decl}")

    # ---- runs
    def start_run(self, run_id: str, settings: dict) -> None:
        self.db.execute("INSERT OR IGNORE INTO runs (id, started_at, settings_json) VALUES (?,?,?)",
                        (run_id, time.time(), json.dumps(settings)))

    def finish_run(self, run_id: str) -> None:
        self.db.execute("UPDATE runs SET finished_at=? WHERE id=?", (time.time(), run_id))

    # ---- calls
    def cached_call(self, request_key: str, max_age_s: float):
        return self.db.execute(
            "SELECT * FROM calls WHERE request_key=? AND status IN ('FOUND','NOT_FOUND') AND retrieved_ts>=? "
            "ORDER BY id DESC LIMIT 1", (request_key, time.time() - max_age_s)).fetchone()

    def record_call(self, **row) -> int:
        row.setdefault("retrieved_ts", time.time())
        cols, qs = ", ".join(row), ", ".join("?" for _ in row)
        return self.db.execute(f"INSERT INTO calls ({cols}) VALUES ({qs})", tuple(row.values())).lastrowid

    def call(self, call_id: int):
        return self.db.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()

    def credits_spent(self, run_id: str) -> float:
        return float(self.db.execute("SELECT COALESCE(SUM(credits),0) c FROM calls WHERE run_id=?",
                                     (run_id,)).fetchone()["c"])

    def usd_spent(self, run_id: str) -> float:
        return float(self.db.execute("SELECT COALESCE(SUM(usd),0) c FROM calls WHERE run_id=?",
                                     (run_id,)).fetchone()["c"])

    def claude_totals(self, run_id: str) -> dict:
        r = self.db.execute("SELECT COUNT(*) n, COALESCE(SUM(tokens_in),0) tin, COALESCE(SUM(tokens_out),0) tout, "
                            "COALESCE(SUM(usd),0) usd FROM calls WHERE run_id=? AND endpoint='/v1/messages'",
                            (run_id,)).fetchone()
        return {"calls": r["n"], "tokens_in": r["tin"], "tokens_out": r["tout"], "usd": round(r["usd"], 4)}

    def ledger(self, run_id: str):
        return self.db.execute("SELECT id, endpoint, status, credits, tokens_in, tokens_out, usd, attempts, "
                               "retrieved_at, error FROM calls WHERE run_id=? ORDER BY id", (run_id,)).fetchall()

    # ---- agent steps
    def add_step(self, **row) -> int:
        row.setdefault("at", now_iso())
        cols, qs = ", ".join(row), ", ".join("?" for _ in row)
        return self.db.execute(f"INSERT INTO agent_steps ({cols}) VALUES ({qs})", tuple(row.values())).lastrowid

    def steps(self, run_id: str, subject: str | None = None):
        if subject:
            return self.db.execute("SELECT * FROM agent_steps WHERE run_id=? AND subject=? ORDER BY id",
                                   (run_id, subject)).fetchall()
        return self.db.execute("SELECT * FROM agent_steps WHERE run_id=? ORDER BY id", (run_id,)).fetchall()

    # ---- facts
    def add_fact(self, **row) -> int:
        cols, qs = ", ".join(row), ", ".join("?" for _ in row)
        return self.db.execute(f"INSERT INTO facts ({cols}) VALUES ({qs})", tuple(row.values())).lastrowid

    def facts(self, run_id: str, subject: str):
        return self.db.execute("SELECT * FROM facts WHERE run_id=? AND subject=? ORDER BY id",
                               (run_id, subject)).fetchall()
