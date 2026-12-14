import html
import logging
import smtplib
import time
from email.message import EmailMessage

from matcher import is_best_fit
from settings import (ALERT_TO, MATCH_THRESHOLD, MAX_ALERT_ITEMS, SMTP_HOST,
                      SMTP_PASSWORD, SMTP_PORT, SMTP_USER)

log = logging.getLogger("notice-board")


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
        if is_best_fit(r, MATCH_THRESHOLD) and r["id"] not in already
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


def send_alerts(conn, results: list[dict], dry_run: bool = False) -> list[dict]:
    """Email one batch for new matches. Returns what was sent (or would be, in dry run)."""
    matches = select_alerts(conn, results)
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