"""
Application tracker: jobs.xlsx.

Sheets:
- "All Roles": open postings passing Stage A (plus tracked closed postings).
- One tab per company with at least one open posting.
- "Best Fit": eligible postings with fit_score >= MATCH_THRESHOLD, sorted by score desc.
- "Hackathons": written by hackathons.py.

Each poll: read edits from every job tab into the database (All Roles wins on conflicts),
then rewrite the workbook from the database.
"""
import json
import logging
import re
import time
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from notice_board import ROOT_DIR
from notice_board.filters import matches
from notice_board.hackathons import SHEET_NAME as HACKATHON_SHEET
from notice_board.hackathons import write_sheet as write_hackathon_sheet
from notice_board.settings import MATCH_THRESHOLD

log = logging.getLogger("notice-board")

XLSX_PATH = ROOT_DIR / "jobs.xlsx"
VALIDATION_ROWS = 2000
MAX_TAB_LEN = 31
INVALID_TAB_CHARS_RE = re.compile(r"[:\\/?*\[\]]")

STATUS_OPTIONS = ["Not Applied", "In progress", "Applied"]
SELECTION_OPTIONS = ["Yes", "No", "Pending"]
OFFER_OPTIONS = ["None", "Pending", "Received", "Accepted", "Declined"]
WRAP_HEADERS = {"Eligibility reason", "Fit summary", "Gaps", "Prep suggestions"}

# (header, database field, column width)
JOB_COLUMNS = [
    ("Company", "company", 22),
    ("Title", "title", 55),
    ("Location", "location", 26),
    ("Apply link", "apply_url", 45),
    ("Listing", "listing_state", 10),
    ("Eligible", "eligible_label", 10),
    ("Match score", "score", 12),
    ("Eligibility reason", "eligibility_reason", 45),
    ("Fit summary", "fit_summary", 50),
    ("Gaps", "gaps", 45),
    ("Prep suggestions", "prep_suggestions", 50),
]
TRACK_COLUMNS = [
    ("Status", "status", 16),
    ("Selection", "selection", 12),
    ("Round", "round_no", 9),
    ("Applied date", "applied_date", 14),
    ("Portal / confirmation link", "portal_link", 40),
    ("Resume used", "resume_used", 16),
    ("Offer status", "offer_status", 15),
    ("Offer date", "offer_date", 14),
    ("Offer details", "offer_details", 30),
    ("Notes", "notes", 40),
]
META_COLUMNS = [
    ("First seen", "first_seen", 18),
    ("Last seen", "last_seen", 18),
    ("Job ID", "job_id", 26),
]
ALL_COLUMNS = JOB_COLUMNS + TRACK_COLUMNS + META_COLUMNS
TRACK_FIELDS = [field for _, field, _ in TRACK_COLUMNS]
HEADERS = [header for header, _, _ in ALL_COLUMNS]
TRACK_HEADERS = {header for header, _, _ in TRACK_COLUMNS}

HEADER_FILL = PatternFill("solid", fgColor="D9D9D9")
TRACK_FILL = PatternFill("solid", fgColor="FFF8E1")
LINK_FONT = Font(color="0563C1", underline="single")

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    job_id        TEXT PRIMARY KEY,
    status        TEXT,
    selection     TEXT,
    round_no      INTEGER,
    applied_date  TEXT,
    portal_link   TEXT,
    resume_used   TEXT,
    offer_status  TEXT,
    offer_date    TEXT,
    offer_details TEXT,
    notes         TEXT,
    updated_at    REAL
);
"""


def ensure_table(conn) -> None:
    conn.executescript(SCHEMA)


def _clean(field: str, value):
    """Normalize one cell read from Excel."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    if field == "round_no":
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None
    return value


def _is_meaningful(field: str, value) -> bool:
    if value is None or value == "":
        return False
    if field == "status" and value == "Not Applied":
        return False
    return True


def _upsert(conn, job_id: str, values: dict, now: float) -> None:
    cols = ", ".join(TRACK_FIELDS)
    placeholders = ", ".join("?" for _ in TRACK_FIELDS)
    updates = ", ".join(f"{f} = excluded.{f}" for f in TRACK_FIELDS)
    conn.execute(
        f"""INSERT INTO applications (job_id, {cols}, updated_at)
            VALUES (?, {placeholders}, ?)
            ON CONFLICT(job_id) DO UPDATE SET {updates}, updated_at = excluded.updated_at""",
        [job_id, *[values[f] for f in TRACK_FIELDS], now],
    )


def sync_from_xlsx(conn, path: Path = XLSX_PATH) -> int:
    """Read tracking columns from every job tab, merge by Job ID, and upsert into DB.

    Non-empty values win. If two tabs disagree on the same job, All Roles wins (with warning).
    Returns number of unique jobs synced.
    """
    if not path.exists():
        return 0

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        # Process "All Roles" first so it always wins on conflicts.
        sheet_order = []
        if "All Roles" in wb.sheetnames:
            sheet_order.append("All Roles")
        for name in wb.sheetnames:
            if name not in ("All Roles", HACKATHON_SHEET):
                sheet_order.append(name)

        merged: dict[str, dict[str, tuple[object, str]]] = {}

        for sheet_name in sheet_order:
            ws = wb[sheet_name]
            rows = ws.iter_rows(values_only=True)
            header = next(rows, None)
            if not header or "Job ID" not in header:
                continue

            pos = {name: i for i, name in enumerate(header) if name}
            job_idx = pos["Job ID"]

            for row in rows:
                job_id = row[job_idx] if job_idx < len(row) else None
                if not job_id:
                    continue
                job_id = str(job_id)
                job_map = merged.setdefault(job_id, {})

                for header_name, field, _ in TRACK_COLUMNS:
                    i = pos.get(header_name)
                    raw = row[i] if i is not None and i < len(row) else None
                    val = _clean(field, raw)

                    if not _is_meaningful(field, val):
                        continue

                    if field not in job_map:
                        job_map[field] = (val, sheet_name)
                    else:
                        existing_val, existing_sheet = job_map[field]
                        if existing_val != val:
                            log.warning(
                                "Tracker conflict for %s (%s): '%s' has %r, '%s' has %r; keeping '%s'",
                                job_id, field, existing_sheet, existing_val, sheet_name, val, existing_sheet,
                            )

        now = time.time()
        for job_id, job_map in merged.items():
            values = {f: job_map[f][0] if f in job_map else None for f in TRACK_FIELDS}
            if not values["status"]:
                values["status"] = "Not Applied"
            _upsert(conn, job_id, values, now)

        conn.commit()
        return len(merged)
    finally:
        wb.close()


def _is_tracked(row) -> bool:
    """True if you've recorded anything about this posting, so it stays in the sheet."""
    return any(row[f] not in (None, "", "Not Applied") for f in TRACK_FIELDS)


def _cell_value(row, field: str):
    if field in ("first_seen", "last_seen"):
        ts = row[field]
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else ""
    if field == "status":
        return row["status"] or "Not Applied"
    value = row[field]
    return "" if value is None else value


def _list(options: list[str]) -> str:
    return '"' + ",".join(options) + '"'


def _add_validations(ws) -> None:
    def add(header: str, dv: DataValidation) -> None:
        letter = get_column_letter(HEADERS.index(header) + 1)
        ws.add_data_validation(dv)
        dv.add(f"{letter}2:{letter}{VALIDATION_ROWS}")

    add("Status", DataValidation(type="list", formula1=_list(STATUS_OPTIONS), allow_blank=True))
    add("Selection", DataValidation(type="list", formula1=_list(SELECTION_OPTIONS), allow_blank=True))
    add("Offer status", DataValidation(type="list", formula1=_list(OFFER_OPTIONS), allow_blank=True))
    add("Round", DataValidation(
        type="whole", operator="greaterThanOrEqual", formula1="0",
        allow_blank=True, showErrorMessage=True,
        error="Enter a whole number, 0 or higher.",
    ))


def _bullets(items) -> str:
    try:
        items = json.loads(items) if isinstance(items, str) else items
    except (TypeError, json.JSONDecodeError):
        return ""
    return "\n".join(f"• {i}" for i in items or [])


def sanitize_tab_name(name: str, used: set[str]) -> str:
    """Sanitise and truncate an Excel tab name to <=31 chars, avoiding collisions (case-insensitive)."""
    cleaned = INVALID_TAB_CHARS_RE.sub("_", (name or "").strip()).strip("'")
    if not cleaned:
        cleaned = "Sheet"
    base = cleaned[:MAX_TAB_LEN].rstrip("'") or "Sheet"
    candidate = base
    n = 2
    while candidate.lower() in used:
        suffix = f"_{n}"
        candidate = base[: MAX_TAB_LEN - len(suffix)].rstrip("'") + suffix
        n += 1
    used.add(candidate.lower())
    return candidate


def _write_job_sheet(ws, rows: list[dict]) -> int:
    ws.append(HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32

    apply_col = HEADERS.index("Apply link") + 1
    for row in rows:
        ws.append([_cell_value(row, field) for _, field, _ in ALL_COLUMNS])
        link = ws.cell(row=ws.max_row, column=apply_col)
        if link.value:
            link.hyperlink = link.value
            link.font = LINK_FONT

    last_row = max(ws.max_row, 2)
    for col_idx, header in enumerate(HEADERS, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = ALL_COLUMNS[col_idx - 1][2]
        if header in TRACK_HEADERS:
            for row_idx in range(2, last_row + 1):
                ws.cell(row=row_idx, column=col_idx).fill = TRACK_FILL
        if header in WRAP_HEADERS:
            for row_idx in range(2, last_row + 1):
                ws.cell(row=row_idx, column=col_idx).alignment = Alignment(
                    vertical="top", wrap_text=True
                )

    _add_validations(ws)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{last_row}"
    ws.column_dimensions[get_column_letter(len(HEADERS))].hidden = True  # Job ID
    return len(rows)


def export_xlsx(conn, path: Path = XLSX_PATH) -> int:
    """Write All Roles, per-company tabs, Best Fit, and Hackathons sheets."""
    rows = conn.execute(
        """SELECT j.id AS job_id, j.company, j.title, j.location, j.apply_url, j.description,
                  j.first_seen, j.last_seen, j.closed_at,
                  m.score, m.result_json,
                  a.status, a.selection, a.round_no, a.applied_date, a.portal_link,
                  a.resume_used, a.offer_status, a.offer_date, a.offer_details, a.notes
           FROM jobs j
           LEFT JOIN applications a ON a.job_id = j.id
           LEFT JOIN matches m ON m.job_id = j.id
           ORDER BY j.first_seen DESC"""
    ).fetchall()

    all_roles: list[dict] = []
    for r in rows:
        row = dict(r)
        row["listing_state"] = "Closed" if row["closed_at"] else "Open"

        match = {}
        if row["result_json"]:
            try:
                match = json.loads(row["result_json"])
            except json.JSONDecodeError:
                match = {}

        if "eligible" in match:
            row["eligible_bool"] = bool(match["eligible"])
            row["eligible_label"] = "Yes" if match["eligible"] else "No"
            row["eligibility_reason"] = match.get("eligibility_reason", "")
            row["score"] = match.get("fit_score", row["score"])
        else:
            row["eligible_bool"] = None
            row["eligible_label"] = ""
            row["eligibility_reason"] = ""
            row["score"] = None

        row["fit_summary"] = match.get("fit_summary", "")
        row["gaps"] = _bullets(match.get("gaps"))
        row["prep_suggestions"] = _bullets(match.get("prep_suggestions"))

        tracked = _is_tracked(row)
        # Closed postings stay out of the sheet unless tracked.
        if row["closed_at"] and not tracked:
            continue
        if not (matches(row["title"], row["location"], row.get("description")) or tracked):
            continue

        all_roles.append(row)

    wb = Workbook()
    used_tabs = {"all roles", "best fit", HACKATHON_SHEET.lower()}

    # 1. All Roles
    ws_all = wb.active
    ws_all.title = "All Roles"
    count = _write_job_sheet(ws_all, all_roles)

    # 2. One tab per company with at least one open posting
    by_company: dict[str, list[dict]] = {}
    for row in all_roles:
        by_company.setdefault(row["company"], []).append(row)

    for company in sorted(by_company):
        comp_rows = by_company[company]
        if not any(not r["closed_at"] for r in comp_rows):
            continue
        tab_name = sanitize_tab_name(company, used_tabs)
        ws_comp = wb.create_sheet(tab_name)
        _write_job_sheet(ws_comp, comp_rows)

    # 3. Best Fit (eligible AND score >= MATCH_THRESHOLD, sorted by score desc)
    best_fit = [
        r for r in all_roles
        if r["eligible_bool"] is True and (r["score"] or 0) >= MATCH_THRESHOLD
    ]
    best_fit.sort(key=lambda r: r["score"] or 0, reverse=True)
    ws_best = wb.create_sheet("Best Fit")
    _write_job_sheet(ws_best, best_fit)

    # 4. Hackathons
    write_hackathon_sheet(wb, conn)

    wb.save(path)
    return count
