"""
Marks postings closed automatically with safeguards.

A posting closes after it's missing from a successful, complete fetch of its own board
for MISSES_TO_CLOSE runs in a row. It reopens if it reappears.

Safeguards:
- Drop guard: if fetched count < 50% of previously open count, treat as incomplete.
- Empty-board guard: 0 postings is treated as incomplete on the first empty run,
  and complete only if the board was empty on the previous run too.
- Greenhouse per-job verification: GET .../jobs/{id}; 200 keeps open, 404 closes.
"""
import logging
import time

import httpx

log = logging.getLogger("notice-board")

MISSES_TO_CLOSE = 2
VERIFY_TIMEOUT = 12


def ensure_columns(conn) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
    if "missed_runs" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN missed_runs INTEGER NOT NULL DEFAULT 0")
    if "closed_at" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN closed_at REAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS board_state (
            company    TEXT PRIMARY KEY,
            last_empty INTEGER NOT NULL DEFAULT 0,
            last_count INTEGER NOT NULL DEFAULT 0,
            updated_at REAL
        );
        """
    )
    conn.commit()


def _get_last_empty(conn, company: str) -> bool:
    row = conn.execute(
        "SELECT last_empty FROM board_state WHERE company = ?", (company,)
    ).fetchone()
    return bool(row["last_empty"]) if row else False


def _set_board_state(conn, company: str, last_empty: bool, last_count: int, now: float) -> None:
    conn.execute(
        """INSERT INTO board_state (company, last_empty, last_count, updated_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(company) DO UPDATE SET
               last_empty = excluded.last_empty,
               last_count = excluded.last_count,
               updated_at = excluded.updated_at""",
        (company, int(last_empty), last_count, now),
    )


def _verify_greenhouse_job(token: str, gh_job_id: str) -> str:
    """Return 'live' on 200, 'closed' on 404, or 'unknown' on error/other status."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{gh_job_id}"
    try:
        resp = httpx.get(url, timeout=VERIFY_TIMEOUT)
    except httpx.HTTPError as exc:
        log.warning("Greenhouse verify network error for %s/%s: %s", token, gh_job_id, exc)
        return "unknown"
    if resp.status_code == 200:
        return "live"
    if resp.status_code == 404:
        return "closed"
    log.warning("Greenhouse verify HTTP %s for %s/%s", resp.status_code, token, gh_job_id)
    return "unknown"


def reconcile(
    conn,
    company: str,
    seen_ids: set[str],
    complete: bool,
    ats: str | None = None,
    token: str | None = None,
) -> dict:
    """Update open/closed state for one company after its fetch."""
    if not complete:
        return {"closed": 0, "reopened": 0, "incomplete": True}

    now = time.time()
    prev_open = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE company = ? AND closed_at IS NULL", (company,)
    ).fetchone()[0]
    was_empty_last_run = _get_last_empty(conn, company)

    if len(seen_ids) == 0:
        if not was_empty_last_run:
            _set_board_state(conn, company, True, 0, now)
            conn.commit()
            log.warning(
                "%s: board returned 0 postings (was not empty last run); "
                "treating as incomplete and closing nothing",
                company,
            )
            return {"closed": 0, "reopened": 0, "incomplete": True}
        log.warning(
            "%s: board returned 0 postings again (empty last run too); treating as complete",
            company,
        )
        _set_board_state(conn, company, True, 0, now)
    else:
        if prev_open > 0 and len(seen_ids) < 0.5 * prev_open:
            _set_board_state(conn, company, False, len(seen_ids), now)
            conn.commit()
            log.warning(
                "%s: fetched %d postings, under 50%% of previously open %d; "
                "treating as incomplete and closing nothing",
                company, len(seen_ids), prev_open,
            )
            return {"closed": 0, "reopened": 0, "incomplete": True}
        _set_board_state(conn, company, False, len(seen_ids), now)

    reopened_rows = conn.execute(
        "SELECT id, title, apply_url FROM jobs WHERE company = ? AND closed_at IS NOT NULL",
        (company,),
    ).fetchall()
    reopened_hits = [r for r in reopened_rows if r["id"] in seen_ids]
    for r in reopened_hits:
        log.info("REOPENED %s — %s | %s", company, r["title"], r["apply_url"] or "")

    # Seen this run: clear the miss counter and reopen if needed.
    if seen_ids:
        conn.executemany(
            "UPDATE jobs SET missed_runs = 0, closed_at = NULL WHERE id = ?",
            [(i,) for i in seen_ids],
        )

    # Open and not seen this run: count a miss.
    missing = [
        r[0] for r in conn.execute(
            "SELECT id FROM jobs WHERE company = ? AND closed_at IS NULL", (company,)
        ) if r[0] not in seen_ids
    ]
    if missing:
        conn.executemany(
            "UPDATE jobs SET missed_runs = missed_runs + 1 WHERE id = ?",
            [(i,) for i in missing],
        )

    # Candidates with enough consecutive misses.
    candidates = conn.execute(
        "SELECT id, title, apply_url FROM jobs "
        "WHERE company = ? AND closed_at IS NULL AND missed_runs >= ?",
        (company, MISSES_TO_CLOSE),
    ).fetchall()

    closed_count = 0
    for c in candidates:
        job_id = c["id"]
        is_gh = (ats == "greenhouse") or job_id.startswith("greenhouse:")
        if is_gh:
            parts = job_id.split(":", 2)
            gh_token = token or (parts[1] if len(parts) == 3 else "")
            gh_id = parts[2] if len(parts) == 3 else ""
            if gh_token and gh_id:
                verdict = _verify_greenhouse_job(gh_token, gh_id)
                if verdict == "live":
                    conn.execute("UPDATE jobs SET missed_runs = 0 WHERE id = ?", (job_id,))
                    log.warning(
                        "Greenhouse verify: %s — %s (%s) returned 200 (still live); not closing",
                        company, c["title"], job_id,
                    )
                    continue
                if verdict != "closed":
                    log.warning(
                        "Greenhouse verify: %s — %s (%s) inconclusive; not closing",
                        company, c["title"], job_id,
                    )
                    continue

        conn.execute("UPDATE jobs SET closed_at = ? WHERE id = ?", (now, job_id))
        log.info("CLOSED %s — %s | %s", company, c["title"], c["apply_url"] or "")
        closed_count += 1

    conn.commit()
    return {"closed": closed_count, "reopened": len(reopened_hits), "incomplete": False}


def recent_closures(conn, days: int = 7) -> list[dict]:
    """Return postings closed within the last `days` days, newest first."""
    cutoff = time.time() - days * 86400
    rows = conn.execute(
        "SELECT company, title, apply_url, closed_at FROM jobs "
        "WHERE closed_at IS NOT NULL AND closed_at >= ? "
        "ORDER BY closed_at DESC",
        (cutoff,),
    ).fetchall()
    return [dict(r) for r in rows]
