"""
Application tracker: the columns you fill in by hand, stored in the database.

Each poll:
1. Reads your edits from jobs.xlsx back into the database.
2. Rewrites jobs.xlsx from the database.

Tracking columns (light yellow) survive every run. Job columns (Company, Title,
Location, Apply link, First seen, Last seen, Job ID) are rewritten each run, so
don't edit those. Save the file in Excel before the next run.
"""
import time
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from filters import matches

XLSX_PATH = Path(__file__).parent / "jobs.xlsx"
VALIDATION_ROWS = 2000  # dropdowns and number checks cover this many rows

STATUS_OPTIONS = ["Not Applied", "In progress", "Applied"]
SELECTION_OPTIONS = ["Yes", "No", "Pending"]
OFFER_OPTIONS = ["None", "Pending", "Received", "Accepted", "Declined"]

# (header, database field, column width)
JOB_COLUMNS = [
    ("Company", "company", 22),
    ("Title", "title", 55),
    ("Location", "location", 26),
    ("Apply link", "apply_url", 45),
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
    """Copy tracking columns from jobs.xlsx into the database. Returns rows read."""
    if not path.exists():
        return 0

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = wb.active.iter_rows(values_only=True)
        header = next(rows, None)
        if not header or "Job ID" not in header:
            return 0

        pos = {name: i for i, name in enumerate(header) if name}
        job_idx = pos["Job ID"]
        now = time.time()
        count = 0

        for row in rows:
            job_id = row[job_idx] if job_idx < len(row) else None
            if not job_id:
                continue

            values = {}
            for header_name, field, _ in TRACK_COLUMNS:
                i = pos.get(header_name)
                raw = row[i] if i is not None and i < len(row) else None
                values[field] = _clean(field, raw)

            if not values["status"]:
                values["status"] = "Not Applied"

            _upsert(conn, str(job_id), values, now)
            count += 1

        conn.commit()
        return count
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


def export_xlsx(conn, path: Path = XLSX_PATH) -> int:
    """Write matching postings and anything you've tracked. Returns the row count."""
    rows = conn.execute(
        """SELECT j.id AS job_id, j.company, j.title, j.location, j.apply_url,
                  j.first_seen, j.last_seen,
                  a.status, a.selection, a.round_no, a.applied_date, a.portal_link,
                  a.resume_used, a.offer_status, a.offer_date, a.offer_details, a.notes
           FROM jobs j
           LEFT JOIN applications a ON a.job_id = j.id
           ORDER BY j.first_seen DESC"""
    ).fetchall()

    wb = Workbook()
    ws = wb.active
    ws.title = "Jobs"
    ws.append(HEADERS)

    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.row_dimensions[1].height = 32

    apply_col = HEADERS.index("Apply link") + 1
    count = 0
    for r in rows:
        if not (matches(r["title"], r["location"]) or _is_tracked(r)):
            continue
        ws.append([_cell_value(r, field) for _, field, _ in ALL_COLUMNS])
        link = ws.cell(row=ws.max_row, column=apply_col)
        if link.value:
            link.hyperlink = link.value
            link.font = LINK_FONT
        count += 1

    last_row = max(ws.max_row, 2)

    for col_idx, header in enumerate(HEADERS, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = ALL_COLUMNS[col_idx - 1][2]
        if header in TRACK_HEADERS:
            for row_idx in range(2, last_row + 1):
                ws.cell(row=row_idx, column=col_idx).fill = TRACK_FILL

    _add_validations(ws)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(HEADERS))}{last_row}"

    # Hide the Job ID column. The sync still reads it.
    ws.column_dimensions[get_column_letter(len(HEADERS))].hidden = True

    wb.save(path)
    return count