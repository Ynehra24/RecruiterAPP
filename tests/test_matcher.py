import json
import sqlite3
import threading

from notice_board import matcher


def test_parallel_scoring_writes_each_result_once(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    matcher.ensure_table(conn)

    monkeypatch.setattr(matcher, "load_resume", lambda: ("2027 CS grad resume", "hash_v1"))
    monkeypatch.setattr(matcher, "SCORE_WORKERS", 4)
    monkeypatch.setattr(matcher, "MAX_MATCHES_PER_CYCLE", 10)

    call_lock = threading.Lock()
    calls = []

    def fake_chat_text(system, user):
        with call_lock:
            calls.append(user)
        if "Job Fail" in user:
            raise matcher.LLMError("simulated error")
        return json.dumps({
            "eligible": True,
            "eligibility_reason": "Fits 2027 grad",
            "fit_score": 82,
            "fit_summary": "Good match",
            "gaps": [],
            "prep_suggestions": ["Practice LeetCode"],
        })

    monkeypatch.setattr(matcher, "chat_text", fake_chat_text)

    jobs = [
        {"id": f"j{i}", "company": "Acme", "title": f"SWE {i}", "location": "IN", "description": "Entry"}
        for i in range(5)
    ] + [
        {"id": "j_fail", "company": "Acme", "title": "Job Fail", "location": "IN", "description": "Entry"}
    ]

    results = matcher.score_jobs(conn, jobs)

    assert len(calls) == 6
    assert len(results) == 5
    rows = conn.execute("SELECT job_id, score FROM matches").fetchall()
    assert len(rows) == 5
    assert {r["job_id"] for r in rows} == {f"j{i}" for i in range(5)}
    conn.close()


def test_content_hash_dedup_and_nexus_prefilter(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    matcher.ensure_table(conn)

    monkeypatch.setattr(matcher, "load_resume", lambda: ("Python PyTorch LLM RAG NLP", "hash_v2"))
    monkeypatch.setattr(matcher, "SCORE_WORKERS", 2)
    monkeypatch.setattr(matcher, "MAX_MATCHES_PER_CYCLE", 10)
    monkeypatch.setattr(matcher, "NEXUS_MIN_SCORE", 35)

    calls = []

    def fake_chat_text(system, user):
        calls.append(user)
        return json.dumps({
            "eligible": True,
            "eligibility_reason": "Fits 2027 grad",
            "fit_score": 88,
            "fit_summary": "Strong AI match",
            "gaps": [],
            "prep_suggestions": [],
        })

    monkeypatch.setattr(matcher, "chat_text", fake_chat_text)

    jobs = [
        # 3 duplicate postings with different IDs -> should call LLM only ONCE
        {"id": "dup1", "company": "Amazon", "title": "ML Engineer", "location": "Bengaluru, IN", "description": "Python PyTorch LLM"},
        {"id": "dup2", "company": "Amazon", "title": "ML Engineer", "location": "Hyderabad, IN", "description": "Python PyTorch LLM"},
        {"id": "dup3", "company": "Amazon", "title": "ML Engineer", "location": "Pune, IN", "description": "Python PyTorch LLM"},
        # Unrelated stack -> dropped by nexus pre-filter with 0 LLM calls
        {"id": "sap1", "company": "Acme", "title": "Software Engineer", "location": "Bengaluru, IN", "description": "SAP Salesforce iOS Swift"},
    ]

    results = matcher.score_jobs(conn, jobs)

    assert len(calls) == 1
    assert len(results) == 4
    by_id = {r["id"]: r for r in results}
    assert by_id["dup1"]["eligible"] is True
    assert by_id["dup2"]["eligible"] is True
    assert by_id["dup3"]["eligible"] is True
    assert by_id["sap1"]["eligible"] is False
    assert "nexus filter" in by_id["sap1"]["eligibility_reason"].lower()
    conn.close()
