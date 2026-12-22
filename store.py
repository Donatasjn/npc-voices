"""Хранилище: партии, персонажи, игроки, переписка (SQLite)."""

import json
import secrets
import sqlite3
import time
from pathlib import Path

# Без похожих символов (0/O, 1/I/L), чтобы код было легко продиктовать за столом.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 6

NPC_TEXT_FIELDS = (
    "name", "role", "public_desc", "personality", "speech", "stats", "knowledge", "limits",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT NOT NULL UNIQUE,
    world TEXT NOT NULL DEFAULT '', paused INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS npcs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    name TEXT NOT NULL, role TEXT NOT NULL DEFAULT '', public_desc TEXT NOT NULL DEFAULT '',
    personality TEXT NOT NULL DEFAULT '', speech TEXT NOT NULL DEFAULT '',
    stats TEXT NOT NULL DEFAULT '', knowledge TEXT NOT NULL DEFAULT '',
    limits TEXT NOT NULL DEFAULT '', secrets TEXT NOT NULL DEFAULT '[]',
    visible INTEGER NOT NULL DEFAULT 0, avatar BLOB, avatar_type TEXT,
    avatar_rev INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS players (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    name TEXT NOT NULL, about TEXT NOT NULL DEFAULT '',
    token TEXT NOT NULL UNIQUE, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    npc_id TEXT NOT NULL REFERENCES npcs(id) ON DELETE CASCADE,
    player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('player', 'npc', 'hint')),
    by_master INTEGER NOT NULL DEFAULT 0, text TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS revealed (
    npc_id TEXT NOT NULL REFERENCES npcs(id) ON DELETE CASCADE,
    player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    secret TEXT NOT NULL, PRIMARY KEY (npc_id, player_id, secret)
);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(npc_id, player_id, id);
"""


def new_id() -> str:
    return secrets.token_urlsafe(9)


class Store:
    def __init__(self, path: Path | str):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def _one(self, sql: str, *args) -> dict | None:
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _all(self, sql: str, *args) -> list[dict]:
        return [dict(row) for row in self.db.execute(sql, args)]

    def _update(self, table: str, row_id: str, fields: dict) -> None:
        # Имена колонок приходят только из кода сервера, не из запроса.
        if fields:
            columns = ", ".join(f"{name} = ?" for name in fields)
            self.db.execute(f"UPDATE {table} SET {columns} WHERE id = ?", (*fields.values(), row_id))

    # --- настройки ---
    def setting(self, key: str, default: str = "") -> str:
        row = self._one("SELECT value FROM settings WHERE key = ?", key)
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

    def master_key(self) -> str:
        key = self.setting("master_key")
        if not key:
            key = secrets.token_urlsafe(24)
            self.set_setting("master_key", key)
        return key

    # --- партии ---
    def create_session(self, name: str, world: str) -> dict:
        session_id = new_id()
        while True:
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if not self.session_by_code(code):
                break
        self.db.execute(
            "INSERT INTO sessions (id, name, code, world, created) VALUES (?, ?, ?, ?, ?)",
            (session_id, name, code, world, time.time()),
        )
        return self.session(session_id)

    def session(self, session_id: str) -> dict | None:
        return self._one("SELECT * FROM sessions WHERE id = ?", session_id)

    def session_by_code(self, code: str) -> dict | None:
        return self._one("SELECT * FROM sessions WHERE code = ?", code.strip().upper())

    def sessions(self) -> list[dict]:
        return self._all(
            """SELECT s.*, (SELECT COUNT(*) FROM npcs WHERE session_id = s.id) AS npc_count,
                      (SELECT COUNT(*) FROM players WHERE session_id = s.id) AS player_count
               FROM sessions s ORDER BY s.created DESC"""
        )

    def update_session(self, session_id: str, fields: dict) -> None:
        self._update("sessions", session_id, fields)

    def delete_session(self, session_id: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    # --- персонажи ---
    @staticmethod
    def _npc(row: dict | None) -> dict | None:
        if row:
            row["secrets"] = json.loads(row["secrets"])
            row["visible"] = bool(row["visible"])
            row["has_avatar"] = bool(row["has_avatar"])
        return row

    _NPC_COLUMNS = (
        "id, session_id, name, role, public_desc, personality, speech, stats, knowledge, "
        "limits, secrets, visible, avatar IS NOT NULL AS has_avatar, avatar_rev, created"
    )

    def create_npc(self, session_id: str, fields: dict) -> dict:
        npc_id = new_id()
        self.db.execute(
            "INSERT INTO npcs (id, session_id, name, created) VALUES (?, ?, ?, ?)",
            (npc_id, session_id, fields["name"], time.time()),
        )
        self.update_npc(npc_id, fields)
        return self.npc(npc_id)

    def npc(self, npc_id: str) -> dict | None:
        return self._npc(self._one(f"SELECT {self._NPC_COLUMNS} FROM npcs WHERE id = ?", npc_id))

    def npcs(self, session_id: str) -> list[dict]:
        rows = self._all(
            f"SELECT {self._NPC_COLUMNS} FROM npcs WHERE session_id = ? ORDER BY created, rowid", session_id
        )
        return [self._npc(row) for row in rows]

    def update_npc(self, npc_id: str, fields: dict) -> None:
        if "secrets" in fields:
            fields = {**fields, "secrets": json.dumps(fields["secrets"], ensure_ascii=False)}
        self._update("npcs", npc_id, fields)

    def delete_npc(self, npc_id: str) -> None:
        self.db.execute("DELETE FROM npcs WHERE id = ?", (npc_id,))

    def set_avatar(self, npc_id: str, data: bytes | None, media_type: str | None) -> None:
        self.db.execute(
            "UPDATE npcs SET avatar = ?, avatar_type = ?, avatar_rev = avatar_rev + 1 WHERE id = ?",
            (data, media_type, npc_id),
        )

    def avatar(self, npc_id: str) -> tuple[bytes, str] | None:
        row = self._one("SELECT avatar, avatar_type FROM npcs WHERE id = ?", npc_id)
        return (row["avatar"], row["avatar_type"]) if row and row["avatar"] else None

    # --- игроки ---
    def create_player(self, session_id: str, name: str, about: str) -> dict:
        player_id = new_id()
        self.db.execute(
            "INSERT INTO players (id, session_id, name, about, token, created) VALUES (?, ?, ?, ?, ?, ?)",
            (player_id, session_id, name, about, secrets.token_urlsafe(24), time.time()),
        )
        return self.player(player_id)

    def player(self, player_id: str) -> dict | None:
        return self._one("SELECT * FROM players WHERE id = ?", player_id)

    def player_by_token(self, token: str) -> dict | None:
        return self._one("SELECT * FROM players WHERE token = ?", token)

    def players(self, session_id: str) -> list[dict]:
        return self._all("SELECT * FROM players WHERE session_id = ? ORDER BY created", session_id)

    def name_taken(self, session_id: str, name: str, except_id: str = "") -> bool:
        # casefold в Python: LOWER() в SQLite не понимает кириллицу.
        return any(
            p["name"].casefold() == name.casefold() and p["id"] != except_id
            for p in self.players(session_id)
        )

    def update_player(self, player_id: str, fields: dict) -> None:
        self._update("players", player_id, fields)

    def delete_player(self, player_id: str) -> None:
        self.db.execute("DELETE FROM players WHERE id = ?", (player_id,))

    # --- переписка ---
    def add_message(self, npc_id: str, player_id: str, kind: str, text: str, by_master: bool = False) -> int:
        cursor = self.db.execute(
            "INSERT INTO messages (npc_id, player_id, kind, by_master, text, created) VALUES (?, ?, ?, ?, ?, ?)",
            (npc_id, player_id, kind, int(by_master), text, time.time()),
        )
        return cursor.lastrowid

    def messages(self, npc_id: str, player_id: str) -> list[dict]:
        return self._all(
            "SELECT id, kind, by_master, text, created FROM messages "
            "WHERE npc_id = ? AND player_id = ? ORDER BY id",
            npc_id, player_id,
        )

    def clear_chat(self, npc_id: str, player_id: str) -> None:
        for table in ("messages", "revealed"):
            self.db.execute(f"DELETE FROM {table} WHERE npc_id = ? AND player_id = ?", (npc_id, player_id))

    def reveal(self, npc_id: str, player_id: str, secrets_: list[str]) -> None:
        """Запоминает, какие секреты персонаж уже рассказал этому игроку."""
        self.db.executemany(
            "INSERT OR IGNORE INTO revealed (npc_id, player_id, secret) VALUES (?, ?, ?)",
            [(npc_id, player_id, text) for text in secrets_],
        )

    def revealed(self, npc_id: str, player_id: str) -> set[str]:
        rows = self._all("SELECT secret FROM revealed WHERE npc_id = ? AND player_id = ?", npc_id, player_id)
        return {row["secret"] for row in rows}

    def chats(self, session_id: str) -> list[dict]:
        """Последнее сообщение каждого разговора партии, свежие сверху."""
        return self._all(
            """SELECT m.npc_id, m.player_id, m.kind, m.text, m.created, c.total
               FROM messages m
               JOIN (SELECT MAX(id) AS last_id, COUNT(*) AS total FROM messages
                     WHERE kind != 'hint' GROUP BY npc_id, player_id) c ON c.last_id = m.id
               JOIN npcs n ON n.id = m.npc_id
               WHERE n.session_id = ? ORDER BY m.id DESC""",
            session_id,
        )
