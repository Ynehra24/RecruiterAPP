import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import time
from datetime import datetime

from notice_board import alerts, closer, hackathons, matcher
from notice_board.config import COMPANIES
from notice_board.fetchers import AMAZON_MAX_PAGES, FETCHERS
from notice_board.filters import matches
from notice_board.settings import OPTIONAL_SOURCES
from notice_board.store import connect, upsert
from notice_board.tracker import XLSX_PATH, ensure_table, export_xlsx, sync_from_xlsx

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("notice-board")

DEFAULT_HOURS = 2


def _fetch_is_complete(company: dict, jobs: list[dict]) -> bool:
    """False when the result may be truncated, so closures are skipped for that board."""
    if company["ats"] == "amazon":
        return len(jobs) < AMAZON_MAX_PAGES * 100
    return True


def _all_matching_jobs(conn) -> list[dict]:
    # Closed postings are never scored or emailed.
    rows = conn.execute(
        "SELECT id, company, title, location, apply_url, description FROM jobs "
        "WHERE closed_at IS NULL ORDER BY first_seen DESC"
    ).fetchall()
    passed: list[dict] = []
    counts: dict[str, list[int]] = {}  # company -> [total, dropped]
    for r in rows:
        comp = r["company"]
        c = counts.setdefault(comp, [0, 0])
        c[0] += 1
        if matches(r["title"], r["location"], r["description"]):
            passed.append(dict(r))
        else:
            c[1] += 1
    for comp in sorted(counts):
        total, dropped = counts[comp]
        log.info("Stage A %s: dropped=%d of %d open (passed=%d)", comp, dropped, total, total - dropped)
    return passed


def _fetch_one(company: dict) -> tuple[dict, list[dict] | None, Exception | None]:
    fetch = FETCHERS.get(company["ats"])
    if fetch is None:
        return company, None, ValueError(f"unsupported ATS '{company['ats']}'")
    try:
        return company, fetch(company["name"], company["token"]), None
    except Exception as exc:
        return company, None, exc


def poll_once(
    dry_run: bool = False,
    rescore: bool = False,
    fetch_only: bool = False,
    score_only: bool = False,
) -> None:
    conn = connect()
    ensure_table(conn)
    closer.ensure_columns(conn)
    matcher.ensure_table(conn)
    alerts.ensure_table(conn)
    hackathons.ensure_tables(conn)

    totals = {"new": 0, "updated": 0, "unchanged": 0}
    new_matching: list[dict] = []
    failed: list[str] = []
    results: list[dict] = []
    sent: list[dict] = []
    closed_total = reopened_total = 0

    try:
        # 1. Fetch every board in parallel (one thread per company), then reconcile on the main thread.
        if not score_only and COMPANIES:
            with ThreadPoolExecutor(max_workers=len(COMPANIES)) as pool:
                futures = [pool.submit(_fetch_one, company) for company in COMPANIES]
                for fut in as_completed(futures):
                    company, jobs, exc = fut.result()
                    if exc is not None:
                        if isinstance(exc, ValueError) and "unsupported ATS" in str(exc):
                            log.warning("%s: %s, skipping", company["name"], exc)
                            continue
                        is_optional = company.get("optional") or company["name"] in OPTIONAL_SOURCES
                        if is_optional:
                            log.warning("%s (optional): fetch failed: %s", company["name"], exc)
                        else:
                            log.error("%s: fetch failed: %s", company["name"], exc)
                            failed.append(company["name"])
                        continue

                    seen_ids: set[str] = set()
                    for job in jobs:
                        seen_ids.add(job["id"])
                        status = upsert(conn, job)
                        totals[status] += 1
                        if status == "new" and matches(job["title"], job["location"], job.get("description")):
                            new_matching.append(job)

                    complete = _fetch_is_complete(company, jobs)
                    if not complete:
                        log.warning("%s: result may be truncated; not closing any of its postings",
                                    company["name"])

                    r = closer.reconcile(
                        conn,
                        company["name"],
                        seen_ids,
                        complete,
                        ats=company["ats"],
                        token=company["token"],
                    )
                    closed_total += r["closed"]
                    reopened_total += r["reopened"]
                    log.info("%s: %d postings fetched", company["name"], len(jobs))

            conn.commit()

        # 2. Score open matching postings. Cached scores are reused.
        if not fetch_only:
            results = matcher.score_jobs(conn, _all_matching_jobs(conn), force=rescore)

            new_ids = {j["id"] for j in new_matching}
            for r in results:
                if r["id"] in new_ids:
                    elig = "ELIGIBLE" if r.get("eligible") else "INELIGIBLE"
                    print(f"\nSCORED {r['score']:>3} [{elig}]  {r['company']} — {r['title']}")
                    print(f"           {r['fit_summary']}")
                    print(f"           Apply: {r['apply_url']}")

            # 3. Email job matches.
            sent = alerts.send_alerts(conn, results, dry_run=dry_run)
            if sent:
                verb = "Would email" if dry_run else "Emailed"
                print(f"\n{verb} {len(sent)} job matches:")
                for r in sent:
                    print(f"  {r['score']:>3}  {r['company']} — {r['title']}")

        # 4. Hackathons.
        if not score_only:
            try:
                hack_sent = hackathons.poll(conn, dry_run=dry_run)
                if hack_sent:
                    verb = "Would email" if dry_run else "Emailed"
                    print(f"\n{verb} {len(hack_sent)} hackathons:")
                    for h in hack_sent:
                        print(f"  {h['platform']:<9} {h['title']} — {h['date_text'] or 'dates not listed'}")
            except Exception:
                log.exception("Hackathon step failed; job polling continued")

        # 5. Tracker: read your edits first, then rewrite the file.
        try:
            picked_up = sync_from_xlsx(conn, XLSX_PATH)
            hackathons.sync_from_sheet(conn, XLSX_PATH)
            if picked_up:
                log.info("Read %d tracker rows back from jobs.xlsx", picked_up)
            saved = export_xlsx(conn)
            log.info("Saved %d rows to jobs.xlsx", saved)
        except PermissionError:
            log.warning(
                "jobs.xlsx is open in Excel or Numbers, so the tracker was skipped this run. "
                "Save and close the file before the next run."
            )
    finally:
        conn.close()

    log.info(
        "Cycle done. new=%d (matching=%d, scored=%d, emailed=%d) updated=%d unchanged=%d "
        "closed=%d reopened=%d failed=%d",
        totals["new"], len(new_matching), len(results), len(sent),
        totals["updated"], totals["unchanged"], closed_total, reopened_total, len(failed),
    )


def poll_forever(hours: float, dry_run: bool, rescore: bool) -> None:
    interval = hours * 3600
    log.info("Polling %d boards every %.1f hours. Ctrl+C to stop.", len(COMPANIES), hours)
    while True:
        started = time.time()
        try:
            poll_once(dry_run=dry_run, rescore=rescore)
        except Exception:
            log.exception("Cycle crashed; will retry on the next interval")
        sleep_for = max(0, interval - (time.time() - started))
        log.info("Next poll in %.0f minutes", sleep_for / 60)
        time.sleep(sleep_for)


def print_close_report(days: int = 7) -> None:
    conn = connect()
    closer.ensure_columns(conn)
    try:
        rows = closer.recent_closures(conn, days=days)
    finally:
        conn.close()
    if not rows:
        print(f"No postings closed in the last {days} days.")
        return
    print(f"Closed postings in the last {days} days ({len(rows)}):")
    for r in rows:
        when = datetime.fromtimestamp(r["closed_at"]).strftime("%Y-%m-%d %H:%M")
        print(f"  [{when}] {r['company']} — {r['title']} | {r['apply_url'] or ''}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Poll job boards and hackathons, score matches, and alert.")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit")
    parser.add_argument("--hours", type=float, default=DEFAULT_HOURS,
                        help="hours between polls (default: %(default)s)")
    parser.add_argument("--dry-run", action="store_true",
                        help="score and show what would be emailed, but send nothing")
    parser.add_argument("--rescore", action="store_true",
                        help="rescore every open matching job, ignoring the cache (costs API calls)")
    parser.add_argument("--fetch-only", action="store_true",
                        help="fetch boards and update tracker without running LLM scoring")
    parser.add_argument("--score-only", action="store_true",
                        help="run Stage A/B scoring and alerts on existing DB postings without fetching boards")
    parser.add_argument("--close-report", action="store_true",
                        help="print all postings closed in the last 7 days with their links and exit")
    args = parser.parse_args()

    if args.close_report:
        print_close_report(7)
        return

    if args.fetch_only and args.score_only:
        parser.error("--fetch-only and --score-only cannot be used together")

    if args.once or args.fetch_only or args.score_only:
        poll_once(
            dry_run=args.dry_run,
            rescore=args.rescore,
            fetch_only=args.fetch_only,
            score_only=args.score_only,
        )
    else:
        try:
            poll_forever(args.hours, dry_run=args.dry_run, rescore=args.rescore)
        except KeyboardInterrupt:
            log.info("Stopped.")


if __name__ == "__main__":
    main()