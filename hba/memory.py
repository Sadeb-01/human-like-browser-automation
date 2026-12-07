"""Persistent memory: tasks, step history, facts and learned skills.

Backed by SQLite so a crashed or interrupted run can be resumed, and so the
agent can recall facts across sessions instead of rediscovering them.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from hba.config import MemoryConfig
from hba.logging_setup import system_logger

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    start_url TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    summary TEXT,
    current_url TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    tool TEXT NOT NULL,
    args TEXT,
    observation TEXT,
    ok INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_steps_task ON steps(task_id, idx);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT,
    content TEXT NOT NULL,
    tags TEXT,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS skills (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    when_to_use TEXT,
    steps TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'builtin',
    uses INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_used_at REAL
);
"""

_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(content, content='facts', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
  INSERT INTO facts_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
  INSERT INTO facts_fts(facts_fts, rowid, content) VALUES('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
  INSERT INTO facts_fts(facts_fts, rowid, content) VALUES('delete', old.id, old.content);
  INSERT INTO facts_fts(rowid, content) VALUES (new.id, new.content);
END;
"""


def _now() -> float:
    return time.time()


class Memory:
    """Thread-safe SQLite memory store."""

    def __init__(self, config: MemoryConfig | None = None) -> None:
        self.config = config or MemoryConfig()
        self.db_path = Path(self.config.db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._fts = True
        with self._lock:
            self._conn.executescript(_SCHEMA)
            try:
                self._conn.executescript(_FTS)
            except sqlite3.OperationalError as exc:  # pragma: no cover - build dependent
                system_logger.warning("SQLite FTS5 unavailable, falling back to LIKE search: %s", exc)
                self._fts = False
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ tasks
    def create_task(self, goal: str, start_url: str | None = None) -> str:
        task_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO tasks (id, goal, start_url, status, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (task_id, goal, start_url, "running", _now(), _now()),
            )
            self._conn.commit()
        system_logger.info("Created task %s", task_id)
        return task_id

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def update_task(self, task_id: str, **fields: Any) -> None:
        allowed = {"status", "summary", "current_url"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        sets = ", ".join(f"{k}=?" for k in updates)
        with self._lock:
            self._conn.execute(
                f"UPDATE tasks SET {sets}, updated_at=? WHERE id=?",
                (*updates.values(), _now(), task_id),
            )
            self._conn.commit()

    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def latest_unfinished_task(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE status='running' ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------ steps
    def add_step(
        self,
        task_id: str,
        idx: int,
        tool: str,
        args: dict[str, Any] | None,
        observation: str,
        ok: bool = True,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO steps (task_id, idx, tool, args, observation, ok, created_at) VALUES (?,?,?,?,?,?,?)",
                (task_id, idx, tool, json.dumps(args or {}, ensure_ascii=False)[:4000],
                 observation[:4000], int(ok), _now()),
            )
            self._conn.commit()

    def get_steps(self, task_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM steps WHERE task_id=? ORDER BY idx ASC"
        params: tuple[Any, ...] = (task_id,)
        if limit:
            query += " LIMIT ?"
            params = (task_id, limit)
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["args"] = json.loads(item["args"] or "{}")
            except json.JSONDecodeError:
                item["args"] = {}
            out.append(item)
        return out

    # ------------------------------------------------------------------ facts
    def remember(self, content: str, task_id: str | None = None, tags: Iterable[str] = ()) -> int:
        tag_str = ",".join(t for t in tags if t)
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO facts (task_id, content, tags, created_at) VALUES (?,?,?,?)",
                (task_id, content.strip(), tag_str, _now()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def search_facts(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        query = (query or "").strip()
        if not query:
            return []
        with self._lock:
            if self._fts:
                try:
                    match = " OR ".join(
                        f'"{w}"' for w in re.findall(r"[\w@.\-]{2,}", query)
                    ) or f'"{query}"'
                    rows = self._conn.execute(
                        "SELECT f.* FROM facts f JOIN facts_fts x ON f.id = x.rowid "
                        "WHERE facts_fts MATCH ? ORDER BY rank LIMIT ?",
                        (match, limit),
                    ).fetchall()
                    if rows:
                        return [dict(r) for r in rows]
                except sqlite3.OperationalError:
                    pass
            rows = self._conn.execute(
                "SELECT * FROM facts WHERE content LIKE ? ORDER BY created_at DESC LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def recent_facts(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM facts ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ skills
    def save_skill(self, name: str, description: str, when_to_use: str, steps: list[str], source: str = "learned") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO skills (name, description, when_to_use, steps, source, created_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
                "description=excluded.description, when_to_use=excluded.when_to_use, steps=excluded.steps",
                (name, description, when_to_use, json.dumps(steps, ensure_ascii=False), source, _now()),
            )
            self._conn.commit()

    def get_skill(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM skills WHERE name=?", (name,)).fetchone()
        return self._row_to_skill(row) if row else None

    def list_skills(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM skills ORDER BY uses DESC, name ASC").fetchall()
        return [self._row_to_skill(r) for r in rows]

    def search_skills(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Keyword match over skill name/description/when_to_use.

        The skills table is small (tens of rows), so LIKE is sufficient and
        avoids an FTS table keyed on a text primary key, which FTS5 cannot do.
        """
        words = [w for w in re.findall(r"[\w\-]{3,}", (query or "").lower())][:8]
        if not words:
            return []
        clauses = " OR ".join(
            "(lower(name) LIKE ? OR lower(description) LIKE ? OR lower(when_to_use) LIKE ?)" for _ in words
        )
        params: list[Any] = []
        for w in words:
            params.extend([f"%{w}%"] * 3)
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM skills WHERE {clauses} ORDER BY uses DESC LIMIT ?", params
            ).fetchall()
        return [self._row_to_skill(r) for r in rows]

    def record_skill_use(self, name: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE skills SET uses = uses + 1, last_used_at=? WHERE name=?", (_now(), name)
            )
            self._conn.commit()

    @staticmethod
    def _row_to_skill(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["steps"] = json.loads(item.get("steps") or "[]")
        except json.JSONDecodeError:
            item["steps"] = []
        return item

    # ------------------------------------------------------------------ reporting
    def stats(self) -> dict[str, int]:
        with self._lock:
            counts = {}
            for table in ("tasks", "steps", "facts", "skills"):
                counts[table] = self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return counts
