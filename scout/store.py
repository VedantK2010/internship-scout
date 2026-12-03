"""SQLite store: every outside call (raw response = evidence, credits = cost ledger), runs, and facts."""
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
    credits REAL NOT NULL DEFAULT 0,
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
"""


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

    def ledger(self, run_id: str):
        return self.db.execute("SELECT id, endpoint, status, credits, attempts, retrieved_at, error FROM calls "
                               "WHERE run_id=? ORDER BY id", (run_id,)).fetchall()

    # ---- facts
    def add_fact(self, **row) -> int:
        cols, qs = ", ".join(row), ", ".join("?" for _ in row)
        return self.db.execute(f"INSERT INTO facts ({cols}) VALUES ({qs})", tuple(row.values())).lastrowid

    def facts(self, run_id: str, subject: str):
        return self.db.execute("SELECT * FROM facts WHERE run_id=? AND subject=? ORDER BY id",
                               (run_id, subject)).fetchall()
