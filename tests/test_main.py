import sqlite3
import threading

from notice_board import main, store


def test_parallel_company_fetch_uses_thread_per_company(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"

    def temp_connect():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(store.SCHEMA)
        return conn

    monkeypatch.setattr(main, "connect", temp_connect)
    monkeypatch.setattr(main, "XLSX_PATH", tmp_path / "jobs.xlsx")
    monkeypatch.setattr(main, "export_xlsx", lambda conn: 0)
    monkeypatch.setattr(main, "sync_from_xlsx", lambda conn, p: 0)
    monkeypatch.setattr(main.hackathons, "poll", lambda conn, dry_run=False: [])
    monkeypatch.setattr(main.hackathons, "sync_from_sheet", lambda conn, p: 0)

    companies = [
        {"name": "CompA", "ats": "fake", "token": "a"},
        {"name": "CompB", "ats": "fake", "token": "b"},
        {"name": "CompC", "ats": "fake", "token": "c"},
    ]
    monkeypatch.setattr(main, "COMPANIES", companies)

    barrier = threading.Barrier(3, timeout=3)
    seen_threads = set()
    lock = threading.Lock()

    def fake_fetch(name, token):
        barrier.wait()  # proves all 3 companies run concurrently in separate threads
        with lock:
            seen_threads.add(threading.get_ident())
        return [{
            "id": f"fake:{token}:1",
            "company": name,
            "title": "Software Engineer",
            "location": "Bengaluru, India",
            "apply_url": f"https://example.com/{token}/1",
            "description": "2027 grad",
        }]

    monkeypatch.setattr(main, "FETCHERS", {"fake": fake_fetch})

    main.poll_once(dry_run=True, fetch_only=True)

    assert len(seen_threads) == 3
    conn = temp_connect()
    count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    conn.close()
    assert count == 3


def test_score_only_skips_fetching(monkeypatch, tmp_path):
    db_path = tmp_path / "test.db"

    def temp_connect():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(store.SCHEMA)
        return conn

    monkeypatch.setattr(main, "connect", temp_connect)
    monkeypatch.setattr(main, "XLSX_PATH", tmp_path / "jobs.xlsx")
    monkeypatch.setattr(main, "export_xlsx", lambda conn: 0)
    monkeypatch.setattr(main, "sync_from_xlsx", lambda conn, p: 0)
    monkeypatch.setattr(main.hackathons, "sync_from_sheet", lambda conn, p: 0)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("fetch should not be called in score_only mode")

    monkeypatch.setattr(main, "COMPANIES", [{"name": "CompA", "ats": "fake", "token": "a"}])
    monkeypatch.setattr(main, "FETCHERS", {"fake": fail_if_called})

    scored_called = []
    monkeypatch.setattr(main.matcher, "score_jobs", lambda conn, jobs, force=False: scored_called.append(len(jobs)) or [])

    main.poll_once(dry_run=True, score_only=True)
    assert scored_called == [0]
