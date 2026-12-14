import json
import sqlite3

from openpyxl import load_workbook

import closer
import hackathons
import matcher
import store
import tracker


def _temp_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(store.SCHEMA)
    closer.ensure_columns(conn)
    matcher.ensure_table(conn)
    tracker.ensure_table(conn)
    hackathons.ensure_tables(conn)
    return conn


def test_tab_name_sanitising_and_collisions():
    used = {"all roles", "best fit", "hackathons"}
    n1 = tracker.sanitize_tab_name("Acme: Bio/Tech?*[1]", used)
    assert len(n1) <= 31
    for ch in r":\/?*[]":
        assert ch not in n1

    long_name = "Very Long Company Name Exceeding Thirty One Characters"
    c1 = tracker.sanitize_tab_name(long_name, used)
    c2 = tracker.sanitize_tab_name(long_name, used)
    c3 = tracker.sanitize_tab_name(long_name.lower(), used)
    assert len(c1) <= 31 and len(c2) <= 31 and len(c3) <= 31
    assert len({c1.lower(), c2.lower(), c3.lower()}) == 3


def test_tracking_merge_across_tabs_all_roles_wins_on_conflict(tmp_path, caplog):
    conn = _temp_conn()
    store.upsert(conn, {
        "id": "greenhouse:stripe:1",
        "company": "Stripe",
        "title": "Software Engineer",
        "location": "Bengaluru, India",
        "apply_url": "https://example.com/1",
        "description": "New grad role",
    })
    conn.execute(
        "INSERT INTO matches (job_id, resume_hash, score, result_json, scored_at) VALUES (?, ?, ?, ?, ?)",
        (
            "greenhouse:stripe:1",
            "hash1",
            85,
            json.dumps({
                "eligible": True,
                "eligibility_reason": "New grad role",
                "fit_score": 85,
                "fit_summary": "Strong match",
                "gaps": [],
                "prep_suggestions": [],
            }),
            1.0,
        ),
    )
    conn.commit()

    xlsx = tmp_path / "jobs.xlsx"
    tracker.export_xlsx(conn, xlsx)

    # Edit All Roles (Status = Applied) and Stripe tab (Status = In progress, Notes = "Followed up")
    wb = load_workbook(xlsx)
    ws_all = wb["All Roles"]
    headers = [c.value for c in ws_all[1]]
    status_col = headers.index("Status") + 1
    notes_col = headers.index("Notes") + 1

    ws_all.cell(row=2, column=status_col, value="Applied")
    ws_stripe = wb["Stripe"]
    ws_stripe.cell(row=2, column=status_col, value="In progress")
    ws_stripe.cell(row=2, column=notes_col, value="Followed up")
    wb.save(xlsx)
    wb.close()

    with caplog.at_level("WARNING"):
        synced = tracker.sync_from_xlsx(conn, xlsx)

    assert synced == 1
    row = conn.execute("SELECT status, notes FROM applications WHERE job_id = 'greenhouse:stripe:1'").fetchone()
    assert row["status"] == "Applied"  # All Roles wins on conflict
    assert row["notes"] == "Followed up"  # non-empty value merged from Stripe tab
    assert any("Tracker conflict" in rec.message for rec in caplog.records)
    conn.close()
