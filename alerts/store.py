"""Remembers what was alerted, per destination, so each bad row is sent once to each."""

import time

from rag.settings import STRUCTURED_DB_PATH
from rag.structured_store import connect

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS alerts_delivery (
        fingerprint TEXT NOT NULL,
        destination TEXT NOT NULL,
        source_name TEXT NOT NULL,
        rule TEXT NOT NULL,
        sent_at REAL NOT NULL,
        PRIMARY KEY (fingerprint, destination)
    )
    """,
    # The report's one open tracking issue (GitHub), so later findings are added as comments.
    """
    CREATE TABLE IF NOT EXISTS alert_issues (
        source_name TEXT PRIMARY KEY,
        issue_number INTEGER NOT NULL
    )
    """,
)


def _prepare(connection):
    for statement in _SCHEMA:
        connection.execute(statement)
    # Carry over alerts recorded by the earlier Slack-only table.
    old = connection.execute("SELECT name FROM sqlite_master WHERE name = 'alerts_sent'").fetchone()
    if old:
        connection.execute(
            "INSERT OR IGNORE INTO alerts_delivery "
            "SELECT fingerprint, 'slack', source_name, rule, sent_at FROM alerts_sent"
        )
        connection.execute("DROP TABLE alerts_sent")


def unsent(findings, destination="slack", db_path=STRUCTURED_DB_PATH):
    """The findings that have not been sent to this destination yet."""
    if not findings:
        return []
    with connect(db_path) as connection:
        _prepare(connection)
        already = {
            row["fingerprint"] for row in connection.execute(
                "SELECT fingerprint FROM alerts_delivery WHERE destination = ?", (destination,)
            )
        }
    return [item for item in findings if item["fingerprint"] not in already]


def mark_sent(findings, destination="slack", db_path=STRUCTURED_DB_PATH):
    """Record findings as sent. Called only after the destination accepted them."""
    if not findings:
        return
    now = time.time()
    with connect(db_path) as connection:
        _prepare(connection)
        connection.executemany(
            "INSERT OR IGNORE INTO alerts_delivery (fingerprint, destination, source_name, rule, sent_at) "
            "VALUES (?, ?, ?, ?, ?)",
            [(f["fingerprint"], destination, f.get("source_document") or "", f["rule"], now) for f in findings],
        )


def issue_for(source_name, db_path=STRUCTURED_DB_PATH):
    """The tracking issue number already opened for this report, or None."""
    with connect(db_path) as connection:
        _prepare(connection)
        row = connection.execute(
            "SELECT issue_number FROM alert_issues WHERE source_name = ?", (source_name,)
        ).fetchone()
    return row["issue_number"] if row else None


def remember_issue(source_name, issue_number, db_path=STRUCTURED_DB_PATH):
    with connect(db_path) as connection:
        _prepare(connection)
        connection.execute(
            "INSERT OR REPLACE INTO alert_issues (source_name, issue_number) VALUES (?, ?)",
            (source_name, issue_number),
        )


def forget_document(source_name, db_path=STRUCTURED_DB_PATH):
    """Drop a deleted report's history so re-uploading it can alert again."""
    with connect(db_path) as connection:
        _prepare(connection)
        connection.execute("DELETE FROM alerts_delivery WHERE source_name = ?", (source_name,))
        connection.execute("DELETE FROM alert_issues WHERE source_name = ?", (source_name,))
