"""Spot-check apply links for closed and open postings in jobs.db.

Run from notice_board/: python check_links.py
"""
import random
import re
import sqlite3
from pathlib import Path

import httpx

DB = Path(__file__).resolve().parent.parent / "jobs.db"
PER_COMPANY = 2
CLOSED_PHRASES = re.compile(
    r"no longer (accepting|available|open)|position (has been|is) (filled|closed)|"
    r"job (not found|has closed|is closed)|this job is no longer|posting (is )?closed",
    re.I,
)
HEADERS = {"User-Agent": "Mozilla/5.0"}


def check(client: httpx.Client, url: str) -> tuple[str, str]:
    try:
        r = client.get(url)
    except Exception as exc:
        return "ERR", type(exc).__name__
    if r.status_code in (404, 410):
        return str(r.status_code), "GONE"
    if CLOSED_PHRASES.search(r.text[:300000]):
        return str(r.status_code), "closed text"
    return str(r.status_code), "no closed text"


def sample(conn, where: str):
    rows = conn.execute(
        f"SELECT company, title, apply_url FROM jobs WHERE {where} ORDER BY company"
    ).fetchall()
    by_company: dict[str, list] = {}
    for r in rows:
        by_company.setdefault(r["company"], []).append(r)
    picked = []
    for lst in by_company.values():
        picked += random.sample(lst, min(PER_COMPANY, len(lst)))
    return picked


def main() -> None:
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    client = httpx.Client(follow_redirects=True, timeout=20, headers=HEADERS)

    for label, where in [
        ("CLOSED (should be dead)", "closed_at IS NOT NULL"),
        ("OPEN (should be live)", "closed_at IS NULL"),
    ]:
        print(f"\n=== {label} ===")
        tally = {"GONE": 0, "closed text": 0, "no closed text": 0, "ERR": 0}
        for r in sample(conn, where):
            status, verdict = check(client, r["apply_url"])
            tally[verdict] = tally.get(verdict, 0) + 1
            print(f"{status:>4} {verdict:<15} {r['company']:<15} {r['title'][:45]:<45} {r['apply_url']}")
        print("Tally:", tally)


if __name__ == "__main__":
    main()