import sqlite3
from types import SimpleNamespace

from notice_board import alerts, closer, store


def test_dead_link_skipped_and_closed_in_db(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    closer.ensure_columns(conn)
    alerts.ensure_table(conn)

    for jid, url in [
        ("j_live", "https://example.com/jobs/1"),
        ("j_404", "https://example.com/jobs/2"),
        ("j_closed_text", "https://example.com/jobs/3"),
    ]:
        store.upsert(conn, {
            "id": jid,
            "company": "Acme",
            "title": "Software Engineer",
            "location": "Bengaluru, IN",
            "apply_url": url,
            "description": "Python",
        })
    conn.commit()

    def fake_get(url, follow_redirects=True, timeout=12, headers=None):
        if url.endswith("/1"):
            return SimpleNamespace(status_code=200, text="Apply now for Software Engineer")
        if url.endswith("/2"):
            return SimpleNamespace(status_code=404, text="Not Found")
        return SimpleNamespace(status_code=200, text="Sorry, this job is no longer available.")

    monkeypatch.setattr(alerts.httpx, "get", fake_get)

    results = [
        {"id": "j_live", "company": "Acme", "title": "Software Engineer", "apply_url": "https://example.com/jobs/1", "eligible": True, "fit_score": 85, "score": 85},
        {"id": "j_404", "company": "Acme", "title": "Software Engineer", "apply_url": "https://example.com/jobs/2", "eligible": True, "fit_score": 90, "score": 90},
        {"id": "j_closed_text", "company": "Acme", "title": "Software Engineer", "apply_url": "https://example.com/jobs/3", "eligible": True, "fit_score": 88, "score": 88},
    ]

    picked = alerts.send_alerts(conn, results, dry_run=True)
    assert [p["id"] for p in picked] == ["j_live"]

    row_404 = conn.execute("SELECT closed_at FROM jobs WHERE id = 'j_404'").fetchone()
    row_txt = conn.execute("SELECT closed_at FROM jobs WHERE id = 'j_closed_text'").fetchone()
    row_live = conn.execute("SELECT closed_at FROM jobs WHERE id = 'j_live'").fetchone()
    assert row_404["closed_at"] is not None
    assert row_txt["closed_at"] is not None
    assert row_live["closed_at"] is None
    conn.close()
