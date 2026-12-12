"""Tiny SQLite layer (stdlib). Phase 1 store; the schema is plain SQL so it can move to PostgreSQL/Supabase later."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT, namespace TEXT NOT NULL, key TEXT NOT NULL,
  value TEXT NOT NULL, source TEXT NOT NULL, confidence REAL NOT NULL, verified INTEGER NOT NULL DEFAULT 0,
  version INTEGER NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL, current INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_mem ON memory(namespace, key, current);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  target TEXT, allowed INTEGER NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
  objective_id TEXT, duration_ms REAL, ok INTEGER, tokens INTEGER, cost_usd REAL, detail TEXT);
CREATE TABLE IF NOT EXISTS objectives (
  id TEXT PRIMARY KEY, text TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
  result TEXT, spent_tokens INTEGER DEFAULT 0, spent_usd REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, objective_id TEXT NOT NULL, title TEXT NOT NULL, capability TEXT NOT NULL,
  depends_on TEXT NOT NULL, agent_id TEXT, status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
  result TEXT, error TEXT, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS gaps (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, objective_id TEXT, capability TEXT NOT NULL,
  proposal TEXT, status TEXT NOT NULL DEFAULT 'open');
"""


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            cols = [r[1] for r in self._conn.execute("PRAGMA table_info(objectives)")]
            if "plan" not in cols:   # lightweight migration for Phase-1 databases
                self._conn.execute("ALTER TABLE objectives ADD COLUMN plan TEXT")
                self._conn.commit()

    @contextmanager
    def tx(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self.tx() as c:
            return c.execute(sql, params).lastrowid
