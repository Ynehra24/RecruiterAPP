import hashlib
import sqlite3
import time
from pathlib import Path

from notice_board import ROOT_DIR

DB_PATH = ROOT_DIR / "jobs.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id           TEXT PRIMARY KEY,
    company      TEXT NOT NULL,
    title        TEXT NOT NULL,
    location     TEXT,
    apply_url    TEXT,
    description  TEXT,
    content_hash TEXT NOT NULL,
    first_seen   REAL NOT NULL,
    last_seen    REAL NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _content_hash(job: dict) -> str:
    raw = "|".join([job["title"], job["location"] or "", job["description"] or ""])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def upsert(conn: sqlite3.Connection, job: dict) -> str:
    """Insert or update a posting. Returns 'new', 'updated', or 'unchanged'."""
    now = time.time()
    digest = _content_hash(job)
    row = conn.execute(
        "SELECT content_hash FROM jobs WHERE id = ?", (job["id"],)
    ).fetchone()

    if row is None:
        conn.execute(
            """INSERT INTO jobs
               (id, company, title, location, apply_url, description,
                content_hash, first_seen, last_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (job["id"], job["company"], job["title"], job["location"],
             job["apply_url"], job["description"], digest, now, now),
        )
        return "new"

    if row["content_hash"] != digest:
        conn.execute(
            """UPDATE jobs
               SET title = ?, location = ?, apply_url = ?, description = ?,
                   content_hash = ?, last_seen = ?
               WHERE id = ?""",
            (job["title"], job["location"], job["apply_url"], job["description"],
             digest, now, job["id"]),
        )
        return "updated"

    conn.execute("UPDATE jobs SET last_seen = ? WHERE id = ?", (now, job["id"]))
    return "unchanged"