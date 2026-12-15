import sqlite3
from datetime import datetime
from unittest.mock import MagicMock

from notice_board import hackathons


def _dt(date_str: str):
    ts = hackathons._deadline_ts(date_str)
    assert ts is not None
    return datetime.fromtimestamp(ts).date()


def test_hackathon_date_ranges():
    assert _dt("Mar 01 - 15, 2027").isoformat() == "2027-03-15"
    assert _dt("Oct 22 - Dec 13, 2026").isoformat() == "2026-12-13"
    assert _dt("Dec 20 - 27, 2026").isoformat() == "2026-12-27"


def test_hackathon_source_disabled_after_three_empty_runs(monkeypatch, caplog):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    hackathons.ensure_tables(conn)

    empty_calls = 0

    def fake_empty():
        nonlocal empty_calls
        empty_calls += 1
        return []

    monkeypatch.setattr(hackathons, "SOURCES", [("mlh", fake_empty)])
    monkeypatch.setattr(hackathons, "send_alerts", lambda c, dry_run=False: [])

    with caplog.at_level("INFO"):
        hackathons.poll(conn, dry_run=True)
        hackathons.poll(conn, dry_run=True)
        hackathons.poll(conn, dry_run=True)
        # 4th run: should skip calling fake_empty and log disabled
        hackathons.poll(conn, dry_run=True)

    assert empty_calls == 3
    assert any("disabled: no data" in rec.message for rec in caplog.records)
    conn.close()
