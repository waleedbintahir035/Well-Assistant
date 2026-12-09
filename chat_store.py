"""Saves chats in the app's SQLite database so they survive closing the browser.

With sign-in on, a chat belongs to the signed-in person (the owner column holds "user:email"), so it follows
them to any browser. With sign-in off it belongs to a random client id the browser keeps in
localStorage, so it follows that browser, not a person. Messages are stored as
sent (role, text, and the answer extras such as citations and timing).
"""

import json
import time

from rag.settings import STRUCTURED_DB_PATH
from rag.structured_store import connect

MAX_MESSAGES = 400
MAX_TEXT = 20000
MAX_EXTRA_BYTES = 200_000
TITLE_LENGTH = 60

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY,
        client_id TEXT NOT NULL,
        document TEXT NOT NULL,
        title TEXT NOT NULL,
        created REAL NOT NULL,
        updated REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS chats_lookup ON chats (client_id, document, updated)",
    """
    CREATE TABLE IF NOT EXISTS chat_messages (
        chat_id TEXT NOT NULL,
        position INTEGER NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        extra_json TEXT,
        PRIMARY KEY (chat_id, position)
    )
    """,
)


class ChatOwnershipError(PermissionError):
    """The chat id exists but belongs to another browser."""


def _prepare(connection):
    for statement in _SCHEMA:
        connection.execute(statement)


def _title(messages):
    first = next((m["content"] for m in messages if m.get("role") == "user" and m.get("content")), "")
    first = " ".join(str(first).split())
    return (first[:TITLE_LENGTH] + ("…" if len(first) > TITLE_LENGTH else "")) or "New chat"


def _clean(messages):
    """Keep only well-formed messages; extras (citations, timing...) go in one JSON field."""
    cleaned = []
    for message in messages[:MAX_MESSAGES]:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            continue
        content = message.get("content")
        if not isinstance(content, str):
            continue
        extra = {key: message[key] for key in ("mode", "meta") if message.get(key) is not None}
        extra_json = json.dumps(extra, ensure_ascii=False) if extra else None
        if extra_json and len(extra_json) > MAX_EXTRA_BYTES:
            extra_json = None  # a huge table is not worth keeping in the chat record
        cleaned.append({"role": message["role"], "content": content[:MAX_TEXT], "extra_json": extra_json})
    return cleaned


def save_chat(chat_id, client_id, document, messages, db_path=STRUCTURED_DB_PATH):
    """Create or replace one chat's messages. Raises ChatOwnershipError for someone else's chat."""
    cleaned = _clean(messages)
    now = time.time()
    with connect(db_path) as connection:
        _prepare(connection)
        row = connection.execute("SELECT client_id FROM chats WHERE id = ?", (chat_id,)).fetchone()
        if row and row["client_id"] != client_id:
            raise ChatOwnershipError(chat_id)
        if row:
            connection.execute(
                "UPDATE chats SET title = ?, document = ?, updated = ? WHERE id = ?",
                (_title(cleaned), document, now, chat_id),
            )
        else:
            connection.execute(
                "INSERT INTO chats (id, client_id, document, title, created, updated) VALUES (?, ?, ?, ?, ?, ?)",
                (chat_id, client_id, document, _title(cleaned), now, now),
            )
        connection.execute("DELETE FROM chat_messages WHERE chat_id = ?", (chat_id,))
        connection.executemany(
            "INSERT INTO chat_messages (chat_id, position, role, content, extra_json) VALUES (?, ?, ?, ?, ?)",
            [(chat_id, i, m["role"], m["content"], m["extra_json"]) for i, m in enumerate(cleaned)],
        )
    return len(cleaned)


def list_chats(client_id, document=None, limit=30, db_path=STRUCTURED_DB_PATH):
    """This browser's chats, newest first. Chats with no messages are not listed."""
    query = (
        "SELECT c.id, c.document, c.title, c.updated, "
        "(SELECT COUNT(*) FROM chat_messages m WHERE m.chat_id = c.id) AS messages "
        "FROM chats c WHERE c.client_id = ? "
    )
    arguments = [client_id]
    if document:
        query += "AND c.document = ? "
        arguments.append(document)
    query += "ORDER BY c.updated DESC LIMIT ?"
    arguments.append(limit)
    with connect(db_path) as connection:
        _prepare(connection)
        rows = connection.execute(query, arguments).fetchall()
    return [dict(row) for row in rows if row["messages"] > 0]


def bootstrap(client_id, max_documents=12, db_path=STRUCTURED_DB_PATH):
    """Everything the page needs at load, in one call: the chat list for every report,
    plus the most recent chat of each report with its messages (so opening a report is instant)."""
    chats = list_chats(client_id, limit=100, db_path=db_path)
    latest = {}
    for chat in chats:
        if chat["document"] in latest or len(latest) >= max_documents:
            continue
        full = get_chat(chat["id"], client_id, db_path)
        if full:
            latest[chat["document"]] = full
    return {"chats": chats, "latest": latest}


def get_chat(chat_id, client_id, db_path=STRUCTURED_DB_PATH):
    """One chat with its messages, or None if it isn't this browser's."""
    with connect(db_path) as connection:
        _prepare(connection)
        chat = connection.execute(
            "SELECT id, document, title, updated FROM chats WHERE id = ? AND client_id = ?",
            (chat_id, client_id),
        ).fetchone()
        if not chat:
            return None
        rows = connection.execute(
            "SELECT role, content, extra_json FROM chat_messages WHERE chat_id = ? ORDER BY position",
            (chat_id,),
        ).fetchall()
    messages = []
    for row in rows:
        message = {"role": row["role"], "content": row["content"]}
        if row["extra_json"]:
            try:
                message.update(json.loads(row["extra_json"]))
            except ValueError:
                pass
        messages.append(message)
    return {**dict(chat), "messages": messages}


def delete_chat(chat_id, client_id, db_path=STRUCTURED_DB_PATH):
    with connect(db_path) as connection:
        _prepare(connection)
        owned = connection.execute(
            "SELECT 1 FROM chats WHERE id = ? AND client_id = ?", (chat_id, client_id)
        ).fetchone()
        if not owned:
            return False
        connection.execute("DELETE FROM chat_messages WHERE chat_id = ?", (chat_id,))
        connection.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
    return True


def delete_for_document(document, db_path=STRUCTURED_DB_PATH):
    """When a report is deleted, its chats go too (for every browser)."""
    with connect(db_path) as connection:
        _prepare(connection)
        ids = [row["id"] for row in connection.execute("SELECT id FROM chats WHERE document = ?", (document,))]
        for chat_id in ids:
            connection.execute("DELETE FROM chat_messages WHERE chat_id = ?", (chat_id,))
        connection.execute("DELETE FROM chats WHERE document = ?", (document,))
    return len(ids)
