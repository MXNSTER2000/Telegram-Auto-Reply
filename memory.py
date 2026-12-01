import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "chats.db"

_lock = threading.Lock()


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path or DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db(db_path: Path | None = None) -> None:
    target = db_path or DB_PATH
    with _lock:
        with closing(_connect(target)) as conn:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS contacts (
                        chat_id INTEGER PRIMARY KEY,
                        label TEXT NOT NULL DEFAULT '',
                        is_group INTEGER NOT NULL DEFAULT 0,
                        notes TEXT NOT NULL DEFAULT '',
                        needs_attention INTEGER NOT NULL DEFAULT 0,
                        last_status TEXT NOT NULL DEFAULT '',
                        last_message_at TEXT NOT NULL DEFAULT '',
                        message_count INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        chat_id INTEGER NOT NULL,
                        tg_message_id INTEGER,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        reply_kind TEXT NOT NULL DEFAULT '',
                        rule_name TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_messages_chat_id ON messages(chat_id, id)"
                )


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def record_interaction(
    chat_id: int,
    label: str,
    is_group: bool,
    user_text: str,
    reply_text: str = "",
    reply_kind: str = "",
    rule_name: str = "",
    source: str = "",
    tg_message_id: int | None = None,
    db_path: Path | None = None,
) -> None:
    """Persist an incoming message and optional bot reply for both history and AI memory."""
    target = db_path or DB_PATH
    init_db(target)
    ts = _now_iso()
    needs_attention = 1 if reply_kind in ("CADANGAN", "GAGAL", "LEWATI") else 0
    added = 1 + (1 if reply_text else 0)

    with _lock:
        with closing(_connect(target)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO contacts (
                        chat_id, label, is_group, needs_attention,
                        last_status, last_message_at, message_count
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(chat_id) DO UPDATE SET
                        label = excluded.label,
                        is_group = excluded.is_group,
                        needs_attention = CASE
                            WHEN excluded.needs_attention = 1 THEN 1
                            WHEN excluded.last_status IN ('AI', 'PREMADE') THEN 0
                            ELSE contacts.needs_attention
                        END,
                        last_status = excluded.last_status,
                        last_message_at = excluded.last_message_at,
                        message_count = contacts.message_count + excluded.message_count
                    """,
                    (chat_id, label, int(is_group), needs_attention, reply_kind, ts, added),
                )
                conn.execute(
                    """
                    INSERT INTO messages (
                        chat_id, tg_message_id, role, content,
                        reply_kind, rule_name, source, created_at
                    )
                    VALUES (?, ?, 'user', ?, ?, ?, '', ?)
                    """,
                    (chat_id, tg_message_id, user_text, reply_kind, rule_name, ts),
                )
                if reply_text:
                    conn.execute(
                        """
                        INSERT INTO messages (
                            chat_id, tg_message_id, role, content,
                            reply_kind, rule_name, source, created_at
                        )
                        VALUES (?, NULL, 'assistant', ?, ?, ?, ?, ?)
                        """,
                        (chat_id, reply_text, reply_kind, rule_name, source, ts),
                    )


def get_ai_history(chat_id: int, limit_pairs: int = 6, db_path: Path | None = None) -> list[dict]:
    """Return recent successful user/assistant turns for LLM context."""
    target = db_path or DB_PATH
    if limit_pairs <= 0 or not target.exists():
        return []
    limit = max(2, int(limit_pairs) * 2)
    with _lock:
        with closing(_connect(target)) as conn:
            rows = conn.execute(
                """
                SELECT role, content
                FROM messages
                WHERE chat_id = ?
                  AND reply_kind NOT IN ('GAGAL', 'LEWATI', 'CADANGAN')
                ORDER BY id DESC
                LIMIT ?
                """,
                (chat_id, limit),
            ).fetchall()
    return [{"role": row["role"], "content": row["content"][:2000]} for row in reversed(rows)]


def get_contact_notes(chat_id: int, db_path: Path | None = None) -> str:
    target = db_path or DB_PATH
    if not target.exists():
        return ""
    with _lock:
        with closing(_connect(target)) as conn:
            row = conn.execute(
                "SELECT notes FROM contacts WHERE chat_id = ?", (chat_id,)
            ).fetchone()
            return str(row["notes"]) if row else ""


def set_contact_notes(chat_id: int, notes: str, db_path: Path | None = None) -> None:
    target = db_path or DB_PATH
    init_db(target)
    with _lock:
        with closing(_connect(target)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO contacts (chat_id, notes)
                    VALUES (?, ?)
                    ON CONFLICT(chat_id) DO UPDATE SET notes = excluded.notes
                    """,
                    (chat_id, notes.strip()),
                )


def set_needs_attention(chat_id: int, flag: bool, db_path: Path | None = None) -> None:
    target = db_path or DB_PATH
    if not target.exists():
        return
    with _lock:
        with closing(_connect(target)) as conn:
            with conn:
                conn.execute(
                    "UPDATE contacts SET needs_attention = ? WHERE chat_id = ?",
                    (1 if flag else 0, chat_id),
                )


def list_contacts(
    filter_mode: str = "Semua", search: str = "", db_path: Path | None = None
) -> list[dict]:
    target = db_path or DB_PATH
    if not target.exists():
        return []
    clauses: list[str] = []
    params: list = []
    if filter_mode == "Perlu Dicek":
        clauses.append("needs_attention = 1")
    elif filter_mode == "Dijawab AI":
        clauses.append("last_status = 'AI'")
    elif filter_mode == "Premade":
        clauses.append("last_status = 'PREMADE'")

    q = search.strip().lower()
    if q:
        clauses.append("(LOWER(label) LIKE ? OR CAST(chat_id AS TEXT) LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with _lock:
        with closing(_connect(target)) as conn:
            rows = conn.execute(
                f"""
                SELECT chat_id, label, is_group, notes, needs_attention,
                       last_status, last_message_at, message_count
                FROM contacts
                {where}
                ORDER BY needs_attention DESC, last_message_at DESC
                """,
                params,
            ).fetchall()
    return [dict(r) for r in rows]


def get_chat_messages(chat_id: int, limit: int = 200, db_path: Path | None = None) -> list[dict]:
    target = db_path or DB_PATH
    if not target.exists():
        return []
    with _lock:
        with closing(_connect(target)) as conn:
            rows = conn.execute(
                """
                SELECT id, role, content, reply_kind, rule_name, source, created_at
                FROM messages
                WHERE chat_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (chat_id, limit),
            ).fetchall()
    return [dict(r) for r in reversed(rows)]


def clear_chat_history(chat_id: int, keep_notes: bool = True, db_path: Path | None = None) -> None:
    target = db_path or DB_PATH
    if not target.exists():
        return
    with _lock:
        with closing(_connect(target)) as conn:
            with conn:
                conn.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
                if keep_notes:
                    conn.execute(
                        """
                        UPDATE contacts
                        SET message_count = 0, needs_attention = 0, last_status = ''
                        WHERE chat_id = ?
                        """,
                        (chat_id,),
                    )
                else:
                    conn.execute("DELETE FROM contacts WHERE chat_id = ?", (chat_id,))
