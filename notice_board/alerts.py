from concurrent.futures import ThreadPoolExecutor
import html
import logging
import re
import smtplib
import time
from email.message import EmailMessage

import httpx

from notice_board.matcher import is_best_fit
from notice_board.settings import (ALERT_TO, MATCH_THRESHOLD, MAX_ALERT_ITEMS, SMTP_HOST,
                      SMTP_PASSWORD, SMTP_PORT, SMTP_USER)

log = logging.getLogger("notice-board")

LINK_TIMEOUT = 12
LINK_HEADERS = {"User-Agent": "Mozilla/5.0"}
CLOSED_PHRASES = re.compile(
    r"no longer (accepting|available|open)|position (has been|is) (filled|closed)|"
    r"job (not found|has closed|is closed)|this job is no longer|posting (is )?closed|"
    r"we couldn't find that job|sorry,?\s+this job is no longer",
    re.I,
)


def ensure_table(conn) -> None:
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS alerts_sent ("
        "job_id TEXT PRIMARY KEY, sent_at REAL NOT NULL);"
    )


def select_alerts(conn, results: list[dict]) -> list[dict]:
    """Top eligible matches at or above the threshold that haven't been emailed. Capped per email."""
    already = {r["job_id"] for r in conn.execute("SELECT job_id FROM alerts_sent")}
    picked = [
        r for r in results
        if is_best_fit(r, MATCH_THRESHOLD)
        and r["id"] not in already
        and str(r.get("apply_url") or "").startswith(("http://", "https://"))
    ]
    picked.sort(key=lambda r: r.get("fit_score", r.get("score", 0)), reverse=True)
    return picked[:MAX_ALERT_ITEMS]


def _build_email(matches: list[dict]) -> tuple[str, str, str]:
    subject = f"[Job alert] {len(matches)} new matches (top score {matches[0]['score']})"

    text_parts, html_parts = [], []
    for m in matches:
        gaps = (m.get("gaps") or [])[:3]
        text_parts.append(
            f"{m['company']} — {m['title']}\n"
            f"Location: {m.get('location') or 'not stated'}\n"
            f"Score: {m['score']}\n"
            f"{m.get('fit_summary', '')}\n"
            + ("Gaps:\n" + "\n".join(f"  - {g}" for g in gaps) + "\n" if gaps else "")
            + f"Apply: {m['apply_url']}\n"
        )
        gap_html = "".join(f"<li>{html.escape(g)}</li>" for g in gaps)
        html_parts.append(
            "<div style='margin-bottom:18px'>"
            f"<h3 style='margin:0'>{html.escape(m['company'])} — {html.escape(m['title'])}</h3>"
            f"<p style='margin:4px 0'>{html.escape(m.get('location') or 'not stated')} · "
            f"Score <b>{m['score']}</b></p>"
            f"<p style='margin:4px 0'>{html.escape(m.get('fit_summary', ''))}</p>"
            + (f"<ul style='margin:4px 0'>{gap_html}</ul>" if gap_html else "")
            + f"<p style='margin:4px 0'><a href='{html.escape(m['apply_url'], quote=True)}'>Apply</a></p>"
            "</div>"
        )

    text = "\n".join(text_parts)
    html_body = "<html><body>" + "".join(html_parts) + "</body></html>"
    return subject, text, html_body


def _check_live_url(url: str) -> str:
    """Return 'live', 'dead', or 'unknown' for a job apply URL."""
    try:
        resp = httpx.get(url, follow_redirects=True, timeout=LINK_TIMEOUT, headers=LINK_HEADERS)
    except httpx.HTTPError as exc:
        log.warning("Link check network error for %s: %s", url, exc)
        return "unknown"
    if resp.status_code in (404, 410):
        return "dead"
    if resp.status_code >= 500 or resp.status_code == 429:
        return "unknown"
    if CLOSED_PHRASES.search(resp.text[:300000]):
        return "dead"
    return "live"


def _filter_live_matches(conn, matches: list[dict]) -> list[dict]:
    """Verify apply URLs before emailing; close dead links in DB and drop them from alerts."""
    if not matches:
        return []
    with ThreadPoolExecutor(max_workers=min(4, len(matches))) as pool:
        verdicts = list(pool.map(_check_live_url, [m["apply_url"] for m in matches]))

    live: list[dict] = []
    now = time.time()
    closed_any = False
    for m, verdict in zip(matches, verdicts):
        if verdict == "dead":
            log.warning("CLOSED (dead link, skipped email) %s — %s | %s",
                        m["company"], m["title"], m["apply_url"])
            conn.execute("UPDATE jobs SET closed_at = ? WHERE id = ?", (now, m["id"]))
            closed_any = True
        else:
            live.append(m)
    if closed_any:
        conn.commit()
    return live


def send_alerts(conn, results: list[dict], dry_run: bool = False) -> list[dict]:
    """Email one batch for new matches. Returns what was sent (or would be, in dry run)."""
    matches = _filter_live_matches(conn, select_alerts(conn, results))
    if not matches:
        return []
    if dry_run:
        return matches

    if not (SMTP_HOST and SMTP_USER and SMTP_PASSWORD and ALERT_TO):
        log.warning("SMTP is not fully set in .env (SMTP_HOST, SMTP_USER, SMTP_PASSWORD, ALERT_TO); "
                    "skipping job email")
        return []

    from email.message import EmailMessage as _EM  # noqa: keep stdlib import local

    subject, text, html_body = _build_email(matches)
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = SMTP_USER
    msg["To"] = ALERT_TO
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(SMTP_USER, SMTP_PASSWORD)
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        # Not recorded as sent, so the next cycle retries them.
        log.error("Job email failed, will retry next cycle: %s", exc)
        return []

    now = time.time()
    conn.executemany(
        "INSERT OR IGNORE INTO alerts_sent (job_id, sent_at) VALUES (?, ?)",
        [(m["id"], now) for m in matches],
    )
    conn.commit()
    log.info("Emailed %d job matches", len(matches))
    return matches