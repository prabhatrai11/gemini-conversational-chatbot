"""SQLite persistence layer for conversations and messages."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import DB_PATH, DEFAULT_MODEL, DEFAULT_SYSTEM_INSTRUCTION, ensure_directories


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _parse_attachments(raw: str | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _extract_stored_names(raw_list: list[str]) -> list[str]:
    names: list[str] = []
    for raw in raw_list:
        for att in _parse_attachments(raw):
            stored = att.get("stored_name")
            if isinstance(stored, str) and stored:
                names.append(stored)
    return names


class Database:
    """Thread-safe SQLite database wrapper for chatbot data."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = (db_path or DB_PATH).resolve()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create database tables and indexes if they do not exist."""
        ensure_directories()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    model TEXT NOT NULL,
                    system_instruction TEXT NOT NULL DEFAULT '',
                    temperature REAL NOT NULL DEFAULT 0.7,
                    max_output_tokens INTEGER,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'model')),
                    content TEXT NOT NULL,
                    attachments_json TEXT NOT NULL DEFAULT '[]',
                    model TEXT,
                    prompt_tokens INTEGER,
                    output_tokens INTEGER,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_conversations_updated_at
                    ON conversations(updated_at DESC);

                CREATE INDEX IF NOT EXISTS idx_messages_conversation_created
                    ON messages(conversation_id, created_at ASC);
                """
            )

    @staticmethod
    def _row_to_conversation(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "model": row["model"],
            "system_instruction": row["system_instruction"],
            "temperature": row["temperature"],
            "max_output_tokens": row["max_output_tokens"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "role": row["role"],
            "content": row["content"],
            "attachments": _parse_attachments(row["attachments_json"]),
            "model": row["model"],
            "prompt_tokens": row["prompt_tokens"],
            "output_tokens": row["output_tokens"],
            "created_at": row["created_at"],
        }

    def list_conversations(self, search: str | None = None) -> list[dict[str, Any]]:
        """List conversations ordered by most recent activity, optionally filtered."""
        query = (search or "").strip()
        with self._connect() as conn:
            if query:
                pattern = f"%{query}%"
                rows = conn.execute(
                    """
                    SELECT
                        c.*,
                        (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                        (
                            SELECT m.content FROM messages m
                            WHERE m.conversation_id = c.id
                            ORDER BY m.rowid DESC LIMIT 1
                        ) AS last_message
                    FROM conversations c
                    WHERE c.title LIKE ? COLLATE NOCASE
                       OR EXISTS (
                           SELECT 1 FROM messages m
                           WHERE m.conversation_id = c.id
                             AND m.content LIKE ? COLLATE NOCASE
                       )
                    ORDER BY c.updated_at DESC
                    """,
                    (pattern, pattern),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                        c.*,
                        (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count,
                        (
                            SELECT m.content FROM messages m
                            WHERE m.conversation_id = c.id
                            ORDER BY m.rowid DESC LIMIT 1
                        ) AS last_message
                    FROM conversations c
                    ORDER BY c.updated_at DESC
                    """
                ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            item = self._row_to_conversation(row)
            item["message_count"] = row["message_count"]
            snippet = (row["last_message"] or "").strip().replace("\n", " ")
            item["preview"] = snippet[:100] + ("..." if len(snippet) > 100 else "")
            results.append(item)
        return results

    def create_conversation(
        self,
        title: str = "New chat",
        model: str | None = None,
        system_instruction: str | None = None,
        temperature: float = 0.7,
        max_output_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Create and return a new conversation."""
        conv_id = uuid.uuid4().hex
        now = utc_now_iso()
        clean_title = (title or "New chat").strip()[:120] or "New chat"
        clean_model = (model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
        clean_sys = DEFAULT_SYSTEM_INSTRUCTION if system_instruction is None else system_instruction.strip()
        clean_temp = max(0.0, min(2.0, float(temperature)))
        clean_max_tokens = int(max_output_tokens) if max_output_tokens else None

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations
                    (id, title, model, system_instruction, temperature, max_output_tokens, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (conv_id, clean_title, clean_model, clean_sys, clean_temp, clean_max_tokens, now, now),
            )
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
        conv = self._row_to_conversation(row)
        conv["message_count"] = 0
        conv["preview"] = ""
        return conv

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        """Fetch a single conversation metadata record by ID."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ?",
                (conversation_id,),
            ).fetchone()
        return self._row_to_conversation(row) if row else None

    def update_conversation(
        self,
        conversation_id: str,
        *,
        title: str | None = None,
        model: str | None = None,
        system_instruction: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        update_max_output_tokens: bool = False,
        touch_updated_at: bool = True,
    ) -> dict[str, Any] | None:
        """Update selected fields on a conversation and return the updated record."""
        updates: list[str] = []
        params: list[Any] = []

        if title is not None:
            clean_title = title.strip()[:120] or "New chat"
            updates.append("title = ?")
            params.append(clean_title)
        if model is not None:
            clean_model = model.strip()
            if clean_model:
                updates.append("model = ?")
                params.append(clean_model)
        if system_instruction is not None:
            updates.append("system_instruction = ?")
            params.append(system_instruction.strip())
        if temperature is not None:
            updates.append("temperature = ?")
            params.append(max(0.0, min(2.0, float(temperature))))
        if update_max_output_tokens:
            updates.append("max_output_tokens = ?")
            params.append(int(max_output_tokens) if max_output_tokens else None)

        if not updates:
            return self.get_conversation(conversation_id)

        if touch_updated_at:
            updates.append("updated_at = ?")
            params.append(utc_now_iso())

        params.append(conversation_id)
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE conversations SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        return self._row_to_conversation(row) if row else None

    def delete_conversation(self, conversation_id: str) -> tuple[bool, list[str]]:
        """Delete a conversation and return (deleted, candidate_upload_names)."""
        with self._connect() as conn:
            att_rows = conn.execute(
                "SELECT attachments_json FROM messages WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchall()
            candidate_names = _extract_stored_names([r["attachments_json"] for r in att_rows])
            cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            return cur.rowcount > 0, candidate_names

    def delete_all_conversations(self) -> tuple[int, list[str]]:
        """Delete every conversation and return (deleted_count, candidate_upload_names)."""
        with self._connect() as conn:
            att_rows = conn.execute("SELECT attachments_json FROM messages").fetchall()
            candidate_names = _extract_stored_names([r["attachments_json"] for r in att_rows])
            cur = conn.execute("DELETE FROM conversations")
            return cur.rowcount, candidate_names

    def get_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        """Fetch all messages in a conversation in chronological order."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM messages
                WHERE conversation_id = ?
                ORDER BY rowid ASC
                """,
                (conversation_id,),
            ).fetchall()
        return [self._row_to_message(row) for row in rows]

    def get_message_with_rowid(self, conversation_id: str, message_id: str) -> tuple[dict[str, Any], int] | None:
        """Fetch a single message and its SQLite rowid for truncation operations."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT rowid AS _rid, * FROM messages WHERE conversation_id = ? AND id = ?",
                (conversation_id, message_id),
            ).fetchone()
        if not row:
            return None
        return self._row_to_message(row), int(row["_rid"])

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        *,
        attachments: list[dict[str, Any]] | None = None,
        model: str | None = None,
        prompt_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Insert a message and update its parent conversation timestamp."""
        msg_id = uuid.uuid4().hex
        now = utc_now_iso()
        att_json = json.dumps(attachments or [])

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO messages
                    (id, conversation_id, role, content, attachments_json, model, prompt_tokens, output_tokens, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (msg_id, conversation_id, role, content, att_json, model, prompt_tokens, output_tokens, now),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, conversation_id),
            )
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
        return self._row_to_message(row)

    def truncate_messages_from_rowid(
        self,
        conversation_id: str,
        rowid: int,
        *,
        inclusive: bool = True,
    ) -> list[str]:
        """Delete messages at/after rowid and return candidate upload filenames."""
        op = ">=" if inclusive else ">"
        with self._connect() as conn:
            att_rows = conn.execute(
                f"SELECT attachments_json FROM messages WHERE conversation_id = ? AND rowid {op} ?",
                (conversation_id, rowid),
            ).fetchall()
            candidate_names = _extract_stored_names([r["attachments_json"] for r in att_rows])
            conn.execute(
                f"DELETE FROM messages WHERE conversation_id = ? AND rowid {op} ?",
                (conversation_id, rowid),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (utc_now_iso(), conversation_id),
            )
        return candidate_names

    def get_unreferenced_uploads(self, candidate_names: list[str]) -> list[str]:
        """Filter candidate upload filenames to those no longer referenced in any message."""
        unique = {name for name in candidate_names if name}
        if not unique:
            return []
        with self._connect() as conn:
            rows = conn.execute("SELECT attachments_json FROM messages WHERE attachments_json != '[]'").fetchall()
        referenced = set(_extract_stored_names([r["attachments_json"] for r in rows]))
        return [name for name in unique if name not in referenced]
