"""SQLite storage with a tiny forward-only migration runner.

Raw Minecraft logs stay on disk as files; only metadata, pointers and small
structured rows live here.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..events import AGENT_SCOPE
from .migrations import MIGRATIONS


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._together = False  # inside all_or_nothing: it does the commit
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self.migrate()

    # -- core -------------------------------------------------------------
    def migrate(self) -> int:
        """Apply pending migrations, each in its own transaction.

        A migration and its schema_version row commit together or not at
        all, so a failure never leaves a half-applied schema behind.
        """
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at REAL NOT NULL)"
            )
            self._conn.commit()
            row = self._conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
            current = row["v"] or 0
            for version, script in MIGRATIONS:
                if version <= current:
                    continue
                # executescript commits anything pending and then runs the
                # script as-is, so the transaction is opened and closed
                # inside the script itself.
                try:
                    self._conn.executescript(
                        "BEGIN;\n"
                        f"{script}\n;"
                        "INSERT INTO schema_version (version, applied_at) "
                        f"VALUES ({int(version)}, {time.time()!r});\n"
                        "COMMIT;"
                    )
                except sqlite3.Error:
                    self._conn.rollback()
                    raise
                current = version
            return current

    @property
    def version(self) -> int:
        row = self._conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
        return row["v"] or 0

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            if not self._together:
                self._conn.commit()
            return cur

    @contextmanager
    def all_or_nothing(self) -> Iterator[None]:
        """Every ``execute`` inside is saved at the end, or none of them when
        something in between fails. Other threads wait for it."""
        with self._lock:
            self._together = True
            try:
                yield
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise
            finally:
                self._together = False

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def insert(self, table: str, values: dict[str, Any]) -> int:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cur = self.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(values.values()))
        return int(cur.lastrowid or 0)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- helpers ----------------------------------------------------------
    def register_server(
        self, server_id: str, name: str, directory: str, type_: str = "fabric"
    ) -> None:
        self.execute(
            "INSERT INTO servers (id, name, directory, created_at, type) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, directory=excluded.directory, "
            "type=excluded.type",
            (server_id, name, directory, time.time(), type_),
        )

    def set_server_software(self, server_id: str, type_: str, loader: str | None) -> None:
        """Record the type and the loader version this app installed."""
        self.execute(
            "UPDATE servers SET type = ?, loader = ? WHERE id = ?", (type_, loader, server_id)
        )

    def server_row(self, server_id: str) -> dict | None:
        return self.query_one("SELECT * FROM servers WHERE id = ?", (server_id,))

    def server_color(self, server_id: str) -> str | None:
        row = self.query_one("SELECT color FROM servers WHERE id = ?", (server_id,))
        return row["color"] if row else None

    def set_server_color(self, server_id: str, color: str) -> None:
        self.execute("UPDATE servers SET color = ? WHERE id = ?", (color, server_id))

    def set_server_order(self, server_ids: list[str]) -> None:
        """The list order on All servers, first to last."""
        with self._lock, self._conn:
            for position, server_id in enumerate(server_ids):
                self._conn.execute(
                    "UPDATE servers SET position = ? WHERE id = ?", (position, server_id)
                )

    def set_server_group(self, server_id: str, group: str | None) -> None:
        self.execute("UPDATE servers SET group_name = ? WHERE id = ?", (group or None, server_id))

    def add_event(
        self,
        server_id: str,
        type_: str,
        message: str,
        level: str = "info",
        data: dict | None = None,
    ) -> int:
        return self.insert(
            "events",
            {
                "server_id": server_id,
                "ts": time.time(),
                "type": type_,
                "level": level,
                "message": message,
                "data": json.dumps(data) if data else None,
            },
        )

    def add_events(self, rows: list[dict[str, Any]]) -> None:
        """Insert many event rows in one transaction."""
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT INTO events (server_id, ts, type, level, message, data) "
                "VALUES (:server_id, :ts, :type, :level, :message, :data)",
                rows,
            )
            self._conn.commit()

    def command_buttons(self, server_id: str) -> list[dict]:
        return self.query(
            "SELECT name, command FROM command_buttons WHERE server_id = ? ORDER BY position",
            (server_id,),
        )

    def set_command_buttons(self, server_id: str, buttons: list[tuple[str, str]]) -> None:
        """Replace a server's command buttons (name, command), in one transaction."""
        with self._lock:
            self._conn.execute("DELETE FROM command_buttons WHERE server_id = ?", (server_id,))
            self._conn.executemany(
                "INSERT INTO command_buttons (server_id, position, name, command) "
                "VALUES (?, ?, ?, ?)",
                [(server_id, i, name, command) for i, (name, command) in enumerate(buttons)],
            )
            self._conn.commit()

    def recent_events(self, server_id: str, limit: int = 100) -> list[dict]:
        """One server's events, plus the agent-wide ones (sign-ins, the
        agent starting), which belong on every server's history."""
        return self.query(
            "SELECT * FROM events WHERE server_id IN (?, ?) ORDER BY ts DESC LIMIT ?",
            (server_id, AGENT_SCOPE, limit),
        )

    def audit_entries(self, limit: int = 100) -> list[dict]:
        return self.query("SELECT * FROM audit_log ORDER BY ts DESC LIMIT ?", (limit,))

    def audit(
        self,
        action: str,
        user: str | None = None,
        target: str | None = None,
        result: str = "ok",
        detail: str | None = None,
        source_ip: str | None = None,
        server_id: str | None = None,
    ) -> int:
        return self.insert(
            "audit_log",
            {
                "ts": time.time(),
                "user": user,
                "source_ip": source_ip,
                "action": action,
                "target": target,
                "result": result,
                "detail": detail,
                "server_id": server_id,
            },
        )

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.query_one("SELECT value FROM settings WHERE key = ?", (key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value), time.time()),
        )

    def prune(self, metrics_days: int = 14, events_keep: int = 5000) -> None:
        cutoff = time.time() - metrics_days * 86400
        self.execute("DELETE FROM metrics WHERE ts < ?", (cutoff,))
        self.execute(
            "DELETE FROM player_hours WHERE hour < ?", (int(time.time() // 3600) - 28 * 24,)
        )
        self.execute(
            "DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT ?)",
            (events_keep,),
        )
        self.execute("DELETE FROM login_attempts WHERE ts < ?", (time.time() - 30 * 86400,))


class ServerDb:
    """One server's handle on the shared database.

    Settings rows are kept apart per server ("server:<id>:<key>"), and audit
    entries record the server. Everything else is the shared Database; the
    queries themselves already filter on server_id.
    """

    def __init__(self, db: Database, server_id: str):
        self.db = db
        self.server_id = server_id

    def __getattr__(self, name: str) -> Any:
        return getattr(self.db, name)

    def _key(self, key: str) -> str:
        return f"server:{self.server_id}:{key}"

    def get_setting(self, key: str, default: Any = None) -> Any:
        return self.db.get_setting(self._key(key), default)

    def set_setting(self, key: str, value: Any) -> None:
        self.db.set_setting(self._key(key), value)

    def audit(self, action: str, **kwargs: Any) -> int:
        kwargs.setdefault("server_id", self.server_id)
        return self.db.audit(action, **kwargs)
