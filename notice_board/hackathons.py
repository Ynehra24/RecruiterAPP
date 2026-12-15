"""
Hackathon feed for Devpost, MLH, Devfolio and Unstop.

- Devpost uses its public JSON endpoint (the one devpost.com itself uses).
- MLH, Devfolio and Unstop are read from schema.org Event data on their pages.
  These are unverified. A page without Event data logs a warning and returns
  nothing; the other sources keep working.

Stores listings in `hackathons`, your registration details in `hackathon_tracker`,
writes a "Hackathons" sheet into jobs.xlsx, and emails new listings that are
online (or in person in India) with a deadline within 14 days, or no deadline.
"""
import hashlib
import html
import json
import logging
import re
import smtplib
import time
from datetime import datetime
from email.message import EmailMessage

import httpx
from dateutil import parser as dateparser
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from notice_board import settings

log = logging.getLogger("notice-board")

TIMEOUT = 20
UA = {"User-Agent": "Mozilla/5.0 (compatible; personal-hackathon-tracker)"}
MLH_SEASON = 2027
ALERT_WINDOW_DAYS = 14
INDIA_WORDS = ("india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai",
               "delhi", "gurugram", "gurgaon", "noida", "chennai", "kolkata")

SHEET_NAME = "Hackathons"
STATUS_OPTIONS = ["Not Registered", "Registered", "Submitted", "Won", "Skipped"]

# (header, width, key)
SHEET_COLS = [
    ("Platform", 12, "platform"),
    ("Title", 50, "title"),
    ("Mode", 11, "mode"),
    ("Location", 24, "location"),
    ("Prize", 16, "prize"),
    ("Dates", 26, "date_text"),
    ("Deadline", 13, "deadline"),
    ("Apply link", 45, "url"),
    ("Status", 16, "status"),
    ("Team name", 20, "team_name"),
    ("Submission link", 40, "submission_link"),
    ("Notes", 40, "notes"),
    ("Copy block", 60, "copy"),
    ("Hackathon ID", 28, "id"),
]
TRACK_HEADERS = {"Status", "Team name", "Submission link", "Notes"}
HEADER_FILL = PatternFill("solid", fgColor="D9D9D9")
TRACK_FILL = PatternFill("solid", fgColor="FFF8E1")
LINK_FONT = Font(color="0563C1", underline="single")

SCHEMA = """
CREATE TABLE IF NOT EXISTS hackathons (
    id TEXT PRIMARY KEY, platform TEXT, title TEXT, url TEXT, organizer TEXT,
    location TEXT, online INTEGER, prize TEXT, date_text TEXT, deadline_ts REAL,
    themes TEXT, content_hash TEXT, first_seen REAL, last_seen REAL
);
CREATE TABLE IF NOT EXISTS hackathon_tracker (
    id TEXT PRIMARY KEY, status TEXT, team_name TEXT, submission_link TEXT,
    notes TEXT, updated_at REAL
);
CREATE TABLE IF NOT EXISTS hackathon_alerts (
    id TEXT PRIMARY KEY, sent_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS hackathon_sources (
    name TEXT PRIMARY KEY, zero_runs INTEGER NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0
);
"""

ZERO_RUNS_TO_DISABLE = 3


def ensure_tables(conn) -> None:
    conn.executescript(SCHEMA)


# ---------- helpers ----------

def _clean(value) -> str:
    if value is None:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(value))
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


SAME_MONTH_RANGE_RE = re.compile(
    r"^\s*([A-Za-z]+)\s+\d{1,2}\s*[-–—]\s*(\d{1,2})(?:,\s*|\s+)(\d{4})\s*$"
)


def _deadline_ts(date_text: str):
    """Parse the end date. Handles 'Mar 01 - 15, 2027' by borrowing the start's month and trailing year."""
    if not date_text:
        return None
    m = SAME_MONTH_RANGE_RE.match(date_text)
    if m:
        month, end_day, year = m.groups()
        last = f"{month} {end_day}, {year}"
    else:
        parts = re.split(r"\s+[-–—]\s+|\s+to\s+", date_text)
        last = parts[-1].strip()
        if len(parts) > 1 and not re.search(r"[A-Za-z]", last):
            last = f"{parts[0].split()[0]} {last}"
            if not re.search(r"\b\d{4}\b", last):
                yr = re.search(r"\b(\d{4})\b", parts[0])
                if yr:
                    last = f"{last}, {yr.group(1)}"
    try:
        return dateparser.parse(last, fuzzy=True).timestamp()
    except (ValueError, OverflowError, TypeError):
        return None

def _record(platform, source_id, *, title, url, organizer="", location="",
            online=False, prize="", date_text="", themes="") -> dict:
    url = _clean(url)
    date_text = _clean(date_text)
    return {
        "id": f"{platform}:{source_id or url}",
        "platform": platform,
        "title": _clean(title),
        "url": url,
        "organizer": _clean(organizer),
        "location": _clean(location),
        "online": bool(online),
        "prize": _clean(prize),
        "date_text": date_text,
        "deadline_ts": _deadline_ts(date_text),
        "themes": _clean(themes),
    }


# ---------- sources ----------

def _devpost_location(h: dict) -> str:
    shown = h.get("displayed_location")
    if isinstance(shown, dict) and shown.get("location"):
        return _clean(shown.get("location"))
    return _clean(h.get("location"))


def fetch_devpost() -> list[dict]:
    out = []
    for status in ("open", "upcoming"):
        for page in range(1, 11):
            resp = httpx.get(
                "https://devpost.com/api/hackathons",
                params={"status": status, "page": page},
                headers=UA, timeout=TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()
            items = data.get("hackathons") or []
            for h in items:
                location = _devpost_location(h)
                themes = ", ".join(
                    _clean(t.get("name")) for t in (h.get("themes") or []) if isinstance(t, dict)
                )
                out.append(_record(
                    "devpost", h.get("id"),
                    title=h.get("title"), url=h.get("url"),
                    organizer=h.get("organization_name"), location=location,
                    online="online" in location.lower(),
                    prize=h.get("prize_amount"),
                    date_text=h.get("submission_period_dates"),
                    themes=themes,
                ))
            pages = (data.get("meta") or {}).get("total_pages", 1)
            if not items or page >= pages:
                break
            time.sleep(1)
    return out


LD_RE = re.compile(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


def _event_objects(page: str):
    for block in LD_RE.findall(page):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        for item in (data if isinstance(data, list) else [data]):
            if not isinstance(item, dict):
                continue
            graph = item.get("@graph")
            nodes = [item] + (graph if isinstance(graph, list) else [])
            for node in nodes:
                if isinstance(node, dict) and "Event" in str(node.get("@type", "")):
                    yield node


def _from_event(platform, ev, page_url) -> dict:
    loc = ev.get("location") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc and isinstance(loc[0], dict) else {}
    if not isinstance(loc, dict):
        loc = {"name": str(loc)}
    addr = loc.get("address")
    city = addr.get("addressLocality", "") if isinstance(addr, dict) else ""
    mode = str(ev.get("eventAttendanceMode", ""))
    location = ", ".join(p for p in (loc.get("name"), city) if p)
    online = "Online" in mode or "Mixed" in mode or "online" in location.lower()
    org = ev.get("organizer")
    organizer = org.get("name") if isinstance(org, dict) else org
    return _record(
        platform, None,
        title=ev.get("name"),
        url=ev.get("url") or page_url,
        organizer=organizer,
        location=location or ("Online" if online else ""),
        online=online,
        date_text=f"{ev.get('startDate', '')} - {ev.get('endDate', '')}",
    )


def _scrape_events(platform: str, page_url: str) -> list[dict]:
    try:
        resp = httpx.get(page_url, headers=UA, timeout=TIMEOUT, follow_redirects=True)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("%s: page fetch failed: %s", platform, exc)
        return []
    items = [_from_event(platform, ev, page_url) for ev in _event_objects(resp.text)]
    items = [i for i in items if i["title"]]
    if not items:
        log.warning("%s: no Event data found at %s (layout may have changed)", platform, page_url)
    return items


SOURCES = [
    ("devpost", fetch_devpost),
    ("mlh", lambda: _scrape_events("mlh", f"https://mlh.io/seasons/{MLH_SEASON}/events")),
    ("devfolio", lambda: _scrape_events("devfolio", "https://devfolio.co/hackathons")),
    ("unstop", lambda: _scrape_events("unstop", "https://unstop.com/hackathons")),
]


# ---------- storage ----------

def _digest(h: dict) -> str:
    raw = "|".join(str(h[k]) for k in ("title", "url", "date_text", "location", "prize", "organizer"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def upsert_all(conn, items: list[dict]) -> dict:
    now = time.time()
    counts = {"new": 0, "updated": 0, "unchanged": 0}
    for h in items:
        digest = _digest(h)
        row = conn.execute(
            "SELECT content_hash FROM hackathons WHERE id = ?", (h["id"],)
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO hackathons (id, platform, title, url, organizer, location, online, prize, "
                "date_text, deadline_ts, themes, content_hash, first_seen, last_seen) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (h["id"], h["platform"], h["title"], h["url"], h["organizer"], h["location"],
                 int(h["online"]), h["prize"], h["date_text"], h["deadline_ts"], h["themes"],
                 digest, now, now),
            )
            counts["new"] += 1
        elif row["content_hash"] != digest:
            conn.execute(
                "UPDATE hackathons SET title=?, url=?, organizer=?, location=?, online=?, prize=?, "
                "date_text=?, deadline_ts=?, themes=?, content_hash=?, last_seen=? WHERE id=?",
                (h["title"], h["url"], h["organizer"], h["location"], int(h["online"]), h["prize"],
                 h["date_text"], h["deadline_ts"], h["themes"], digest, now, h["id"]),
            )
            counts["updated"] += 1
        else:
            conn.execute("UPDATE hackathons SET last_seen=? WHERE id=?", (now, h["id"]))
            counts["unchanged"] += 1
    conn.commit()
    return counts


def _keep(h: dict, now: float) -> bool:
    """Not past its deadline, and online, in India, or location not known."""
    if h["deadline_ts"] and h["deadline_ts"] < now - 86400:
        return False
    location = (h["location"] or "").strip()
    if h["online"] or not location:
        return True
    return any(word in location.lower() for word in INDIA_WORDS)


# ---------- email ----------

def _pick_alerts(conn, now: float) -> list[dict]:
    cutoff = now + ALERT_WINDOW_DAYS * 86400
    rows = conn.execute(
        "SELECT * FROM hackathons WHERE id NOT IN (SELECT id FROM hackathon_alerts)"
    ).fetchall()
    picks = []
    for r in rows:
        h = dict(r)
        if not _keep(h, now):
            continue
        if h["deadline_ts"] and h["deadline_ts"] > cutoff:
            continue  # alerted once its deadline enters the window
        picks.append(h)
    return sorted(picks, key=lambda h: h["deadline_ts"] or float("inf"))


def send_alerts(conn, dry_run: bool = False) -> list[dict]:
    now = time.time()
    picks = _pick_alerts(conn, now)
    if not picks or dry_run:
        return picks

    if not (settings.SMTP_HOST and settings.SMTP_USER and settings.SMTP_PASSWORD and settings.ALERT_TO):
        log.warning("SMTP is not fully set in .env; skipping hackathon email")
        return []

    lines = []
    for h in picks:
        where = "Online" if h["online"] else h["location"]
        lines.append(
            f"{h['title']} ({h['platform']})\n"
            f"{h['date_text'] or 'dates not listed'} · {where} · prize: {h['prize'] or 'n/a'}\n"
            f"{h['url']}"
        )

    msg = EmailMessage()
    msg["Subject"] = f"[Hackathon] {len(picks)} new or closing soon"
    msg["From"] = settings.SMTP_USER
    msg["To"] = settings.ALERT_TO
    msg.set_content("\n\n".join(lines))

    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=30) as smtp:
            smtp.starttls()
            smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        log.error("Hackathon email failed, will retry next cycle: %s", exc)
        return []

    conn.executemany(
        "INSERT OR IGNORE INTO hackathon_alerts (id, sent_at) VALUES (?, ?)",
        [(h["id"], now) for h in picks],
    )
    conn.commit()
    return picks


# ---------- entry point ----------

def poll(conn, dry_run: bool = False) -> list[dict]:
    ensure_tables(conn)
    items = []
    for name, fetch in SOURCES:
        row = conn.execute(
            "SELECT zero_runs, disabled FROM hackathon_sources WHERE name = ?", (name,)
        ).fetchone()
        if row and row["disabled"]:
            log.info("hackathons %s: disabled: no data", name)
            continue

        try:
            got = fetch()
        except Exception as exc:  # one source must not stop the others
            log.warning("hackathons %s: fetch failed: %s", name, exc)
            continue

        if len(got) == 0:
            zero_runs = (row["zero_runs"] if row else 0) + 1
            disabled = int(zero_runs >= ZERO_RUNS_TO_DISABLE)
            conn.execute(
                """INSERT INTO hackathon_sources (name, zero_runs, disabled)
                   VALUES (?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET
                       zero_runs = excluded.zero_runs,
                       disabled = excluded.disabled""",
                (name, zero_runs, disabled),
            )
            if disabled:
                log.warning("hackathons %s: disabled: no data (0 listings for %d consecutive runs)",
                            name, zero_runs)
            else:
                log.info("hackathons %s: 0 listings (%d/%d consecutive empty runs)",
                         name, zero_runs, ZERO_RUNS_TO_DISABLE)
        else:
            conn.execute(
                """INSERT INTO hackathon_sources (name, zero_runs, disabled)
                   VALUES (?, 0, 0)
                   ON CONFLICT(name) DO UPDATE SET zero_runs = 0, disabled = 0""",
                (name,),
            )
            log.info("hackathons %s: %d listings", name, len(got))
            items.extend(got)

    conn.commit()
    counts = upsert_all(conn, items)
    sent = send_alerts(conn, dry_run=dry_run)
    log.info("Hackathons: listings=%d new=%d updated=%d alerts=%d",
             len(items), counts["new"], counts["updated"], len(sent))
    return sent


# ---------- Excel sheet ----------

def _copy_block() -> str:
    fields = [
        ("Name", settings.HACK_NAME), ("Email", settings.HACK_EMAIL),
        ("GitHub", settings.HACK_GITHUB), ("LinkedIn", settings.HACK_LINKEDIN),
        ("Team", settings.HACK_TEAM), ("Pitch", settings.HACK_PITCH),
    ]
    return "\n".join(f"{k}: {v}" for k, v in fields if v)


def write_sheet(wb, conn) -> int:
    """Add the Hackathons sheet to an open workbook. Returns the row count."""
    ws = wb.create_sheet(SHEET_NAME)
    headers = [h for h, _, _ in SHEET_COLS]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32

    now = time.time()
    copy = _copy_block()
    rows = conn.execute(
        "SELECT h.*, t.status, t.team_name, t.submission_link, t.notes "
        "FROM hackathons h LEFT JOIN hackathon_tracker t ON t.id = h.id "
        "ORDER BY h.deadline_ts IS NULL, h.deadline_ts"
    ).fetchall()

    link_col = headers.index("Apply link") + 1
    count = 0
    for r in rows:
        d = dict(r)
        tracked = d["status"] not in (None, "", "Not Registered")
        if not (tracked or _keep(d, now)):
            continue
        d["mode"] = "Online" if d["online"] else "In person"
        d["deadline"] = (datetime.fromtimestamp(d["deadline_ts"]).strftime("%Y-%m-%d")
                         if d["deadline_ts"] else "")
        d["status"] = d["status"] or "Not Registered"
        d["copy"] = copy

        ws.append([d.get(key) if d.get(key) is not None else "" for _, _, key in SHEET_COLS])
        link = ws.cell(row=ws.max_row, column=link_col)
        if link.value:
            link.hyperlink = link.value
            link.font = LINK_FONT
        count += 1

    last = max(ws.max_row, 2)
    for idx, (header, width, _) in enumerate(SHEET_COLS, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
        if header in TRACK_HEADERS:
            for r_idx in range(2, last + 1):
                ws.cell(row=r_idx, column=idx).fill = TRACK_FILL

    copy_col = headers.index("Copy block") + 1
    for r_idx in range(2, last + 1):
        ws.cell(row=r_idx, column=copy_col).alignment = Alignment(wrap_text=True, vertical="top")

    dv = DataValidation(type="list", formula1='"' + ",".join(STATUS_OPTIONS) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    status_letter = get_column_letter(headers.index("Status") + 1)
    dv.add(f"{status_letter}2:{status_letter}2000")

    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{last}"
    ws.column_dimensions[get_column_letter(len(headers))].hidden = True
    log.info("Hackathon sheet: %d of %d listings written", count, len(rows))
    return count


def _cell(row, i):
    if i is None or i >= len(row):
        return None
    v = row[i]
    if isinstance(v, str):
        v = v.strip()
    return v or None


def sync_from_sheet(conn, path) -> int:
    """Copy your edits on the Hackathons sheet back into the database."""
    if not path.exists():
        return 0
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if SHEET_NAME not in wb.sheetnames:
            return 0
        rows = wb[SHEET_NAME].iter_rows(values_only=True)
        header = next(rows, None) or ()
        pos = {name: i for i, name in enumerate(header) if name}
        if "Hackathon ID" not in pos:
            return 0

        now = time.time()
        count = 0
        for row in rows:
            hid = _cell(row, pos["Hackathon ID"])
            if not hid:
                continue
            conn.execute(
                "INSERT INTO hackathon_tracker (id, status, team_name, submission_link, notes, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status, team_name=excluded.team_name, "
                "submission_link=excluded.submission_link, notes=excluded.notes, "
                "updated_at=excluded.updated_at",
                (str(hid),
                 _cell(row, pos.get("Status")) or "Not Registered",
                 _cell(row, pos.get("Team name")),
                 _cell(row, pos.get("Submission link")),
                 _cell(row, pos.get("Notes")),
                 now),
            )
            count += 1
        conn.commit()
        return count
    finally:
        wb.close()