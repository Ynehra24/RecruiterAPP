import sqlite3
from types import SimpleNamespace

from notice_board import closer, store


def _temp_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    closer.ensure_columns(conn)
    return conn


def _insert_job(conn, job_id: str, company: str, title: str = "Software Engineer"):
    store.upsert(conn, {
        "id": job_id,
        "company": company,
        "title": title,
        "location": "US",
        "apply_url": f"https://example.com/{job_id}",
        "description": "",
    })
    conn.commit()


def test_miss_counter_closes_after_two_misses():
    conn = _temp_conn()
    _insert_job(conn, "lever:acme:1", "Acme")
    _insert_job(conn, "lever:acme:2", "Acme")

    # Run 1: job 2 missing (50% >= 50% so complete=True)
    r1 = closer.reconcile(conn, "Acme", {"lever:acme:1"}, True, ats="lever")
    assert r1["closed"] == 0
    row2 = conn.execute("SELECT missed_runs, closed_at FROM jobs WHERE id = 'lever:acme:2'").fetchone()
    assert row2["missed_runs"] == 1
    assert row2["closed_at"] is None

    # Run 2: job 2 missing again -> closes
    r2 = closer.reconcile(conn, "Acme", {"lever:acme:1"}, True, ats="lever")
    assert r2["closed"] == 1
    row2 = conn.execute("SELECT closed_at FROM jobs WHERE id = 'lever:acme:2'").fetchone()
    assert row2["closed_at"] is not None
    conn.close()


def test_drop_guard_skips_closing_under_50_percent():
    conn = _temp_conn()
    for i in range(4):
        _insert_job(conn, f"lever:acme:{i}", "Acme")

    # Only 1 of 4 returned (25% < 50%) -> incomplete, closes nothing, does not increment misses
    r = closer.reconcile(conn, "Acme", {"lever:acme:0"}, True, ats="lever")
    assert r["incomplete"] is True
    assert r["closed"] == 0
    misses = [row["missed_runs"] for row in conn.execute("SELECT missed_runs FROM jobs")]
    assert misses == [0, 0, 0, 0]
    conn.close()


def test_empty_board_guard_requires_two_empty_runs():
    conn = _temp_conn()
    _insert_job(conn, "lever:acme:1", "Acme")

    # 1st empty run -> incomplete
    r1 = closer.reconcile(conn, "Acme", set(), True, ats="lever")
    assert r1["incomplete"] is True
    assert r1["closed"] == 0

    # 2nd empty run -> complete (1st miss)
    r2 = closer.reconcile(conn, "Acme", set(), True, ats="lever")
    assert r2["incomplete"] is False
    assert r2["closed"] == 0

    # 3rd empty run -> complete (2nd miss -> closes)
    r3 = closer.reconcile(conn, "Acme", set(), True, ats="lever")
    assert r3["incomplete"] is False
    assert r3["closed"] == 1
    conn.close()


def test_greenhouse_per_job_verification(monkeypatch):
    conn = _temp_conn()
    _insert_job(conn, "greenhouse:stripe:100", "Stripe")
    _insert_job(conn, "greenhouse:stripe:200", "Stripe")
    _insert_job(conn, "greenhouse:stripe:300", "Stripe")
    _insert_job(conn, "greenhouse:stripe:400", "Stripe")

    # 200 & 300 missing on run 1 (2/4 = 50%, passes drop guard)
    closer.reconcile(conn, "Stripe", {"greenhouse:stripe:100", "greenhouse:stripe:400"}, True, ats="greenhouse", token="stripe")

    # Mock httpx.get: job 200 returns 200 (still live), job 300 returns 404 (closed)
    def fake_get(url, timeout=12):
        if url.endswith("/200"):
            return SimpleNamespace(status_code=200)
        if url.endswith("/300"):
            return SimpleNamespace(status_code=404)
        return SimpleNamespace(status_code=500)

    monkeypatch.setattr(closer.httpx, "get", fake_get)

    r2 = closer.reconcile(conn, "Stripe", {"greenhouse:stripe:100", "greenhouse:stripe:400"}, True, ats="greenhouse", token="stripe")
    assert r2["closed"] == 1

    row200 = conn.execute("SELECT closed_at, missed_runs FROM jobs WHERE id = 'greenhouse:stripe:200'").fetchone()
    row300 = conn.execute("SELECT closed_at FROM jobs WHERE id = 'greenhouse:stripe:300'").fetchone()
    assert row200["closed_at"] is None
    assert row200["missed_runs"] == 0
    assert row300["closed_at"] is not None
    conn.close()
