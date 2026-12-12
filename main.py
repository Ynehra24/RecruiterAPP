import argparse
import logging
import time

from config import COMPANIES
from fetchers import FETCHERS
from filters import matches
from store import connect, upsert
from tracker import ensure_table, export_xlsx, sync_from_xlsx

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("notice-board")

DEFAULT_HOURS = 2


def poll_once() -> None:
    conn = connect()
    ensure_table(conn)
    totals = {"new": 0, "updated": 0, "unchanged": 0}
    new_matches = 0
    failed = []

    try:
        for company in COMPANIES:
            fetch = FETCHERS.get(company["ats"])
            if fetch is None:
                log.warning("%s: unsupported ATS '%s', skipping", company["name"], company["ats"])
                continue

            try:
                jobs = fetch(company["name"], company["token"])
            except Exception as exc:
                log.error("%s: fetch failed: %s", company["name"], exc)
                failed.append(company["name"])
                continue

            for job in jobs:
                status = upsert(conn, job)
                totals[status] += 1

                if status == "new" and matches(job["title"], job["location"]):
                    new_matches += 1
                    print(f"\nNEW  {job['company']} — {job['title']}")
                    print(f"     Location: {job['location'] or 'n/a'}")
                    print(f"     Apply:    {job['apply_url']}")

            log.info("%s: %d postings fetched", company["name"], len(jobs))

        conn.commit()

        try:
            # Read your edits first, so the export doesn't overwrite them.
            picked_up = sync_from_xlsx(conn)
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
        "Cycle done. new=%d (matching=%d) updated=%d unchanged=%d failed=%d",
        totals["new"], new_matches, totals["updated"], totals["unchanged"], len(failed),
    )


def poll_forever(hours: float) -> None:
    interval = hours * 3600
    log.info("Polling %d boards every %.1f hours. Ctrl+C to stop.", len(COMPANIES), hours)
    while True:
        started = time.time()
        try:
            poll_once()
        except Exception:
            log.exception("Cycle crashed; will retry on the next interval")
        sleep_for = max(0, interval - (time.time() - started))
        log.info("Next poll in %.0f minutes", sleep_for / 60)
        time.sleep(sleep_for)


def main() -> None:
    parser = argparse.ArgumentParser(description="Poll job boards for new postings.")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit")
    parser.add_argument("--hours", type=float, default=DEFAULT_HOURS,
                        help="hours between polls (default: %(default)s)")
    args = parser.parse_args()

    if args.once:
        poll_once()
    else:
        try:
            poll_forever(args.hours)
        except KeyboardInterrupt:
            log.info("Stopped.")


if __name__ == "__main__":
    main()