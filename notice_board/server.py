"""
Lightweight local HTTP server for the Job Notice Board desktop UI.

Binds to 127.0.0.1 only, uses a read-only SQLite connection for reads,
and sleeps in accept() until a request arrives (no background threads).
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

from notice_board import ROOT_DIR, filters, hackathons, tracker

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
VALID_STATUSES = {"Not applied", "Not Applied", "Applied", "Interviewing", "Rejected", "Offer"}


def resolve_data_dir(explicit: str | None = None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env_dir = os.environ.get("NOTICE_BOARD_DATA_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    candidates.append(Path.cwd())
    candidates.append(ROOT_DIR)
    candidates.append(Path.home() / "RecruiterAPP")

    for p in candidates:
        if (p / "jobs.db").exists():
            return p.resolve()
    return candidates[-1].resolve()


def resolve_ui_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "ui"
    return ROOT_DIR / "ui"


def _load_safe_settings(data_dir: Path) -> dict:
    load_dotenv(data_dir / ".env", override=False)

    def _int(k: str, d: int) -> int:
        try:
            return int(os.environ.get(k, d))
        except ValueError:
            return d

    return {
        "match_threshold": _int("MATCH_THRESHOLD", 70),
        "max_matches_per_cycle": _int("MAX_MATCHES_PER_CYCLE", 50),
        "score_workers": _int("SCORE_WORKERS", 4),
        "nexus_min_score": _int("NEXUS_MIN_SCORE", 35),
        "include_us_roles": os.environ.get("INCLUDE_US_ROLES", "").strip().lower() in ("1", "true", "yes"),
        "include_europe_roles": os.environ.get("INCLUDE_EUROPE_ROLES", "true").strip().lower() in ("1", "true", "yes"),
        "poll_interval_hours": 2,
        "resume_path": os.environ.get("RESUME_PATH", "").strip(),
        "data_dir": str(data_dir),
    }


def _ro_connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _rw_connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _format_ts(ts: float | None) -> str:
    if not ts:
        return "Never"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _normalize_status(val: str | None) -> str:
    if not val or val.strip().lower() == "not applied":
        return "Not applied"
    return val.strip()


def fetch_dashboard_data(data_dir: Path) -> dict:
    db_path = data_dir / "jobs.db"
    cfg = _load_safe_settings(data_dir)
    threshold = cfg["match_threshold"]

    if not db_path.exists():
        return {
            "last_poll": "Database not found",
            "counts": {"best_fit": 0, "all_roles": 0, "hackathons": 0, "companies": {}},
            "best_fit": [],
            "all_roles": [],
            "hackathons": [],
            "settings": cfg,
        }

    conn = _ro_connect(db_path)
    try:
        # Last poll timestamp from board_state or jobs.last_seen
        last_ts = None
        try:
            r = conn.execute("SELECT MAX(updated_at) AS ts FROM board_state").fetchone()
            last_ts = r["ts"] if r else None
        except sqlite3.OperationalError:
            last_ts = None
        if not last_ts:
            r = conn.execute("SELECT MAX(last_seen) AS ts FROM jobs").fetchone()
            last_ts = r["ts"] if r else None

        rows = conn.execute(
            """SELECT j.id AS job_id, j.company, j.title, j.location, j.apply_url, j.description,
                      j.first_seen, j.last_seen, j.closed_at,
                      m.score, m.result_json,
                      a.status
               FROM jobs j
               LEFT JOIN applications a ON a.job_id = j.id
               LEFT JOIN matches m ON m.job_id = j.id
               WHERE j.closed_at IS NULL
               ORDER BY j.first_seen DESC"""
        ).fetchall()

        all_roles = []
        best_fit = []
        company_counts: dict[str, int] = {}

        for r in rows:
            if not filters.matches(r["title"], r["location"], r["description"]):
                continue

            match = {}
            if r["result_json"]:
                try:
                    match = json.loads(r["result_json"])
                except json.JSONDecodeError:
                    match = {}

            eligible = match.get("eligible") if "eligible" in match else None
            score = match.get("fit_score", r["score"]) if "eligible" in match else None
            item = {
                "id": r["job_id"],
                "company": r["company"],
                "title": r["title"],
                "location": r["location"] or "",
                "apply_url": r["apply_url"] or "",
                "eligible": eligible,
                "eligibility_reason": match.get("eligibility_reason", ""),
                "score": score,
                "fit_summary": match.get("fit_summary", ""),
                "status": _normalize_status(r["status"]),
                "first_seen": _format_ts(r["first_seen"]),
            }
            all_roles.append(item)
            company_counts[r["company"]] = company_counts.get(r["company"], 0) + 1

            if eligible is True and (score or 0) >= threshold:
                best_fit.append(item)

        best_fit.sort(key=lambda x: x["score"] or 0, reverse=True)
        sorted_companies = dict(sorted(company_counts.items(), key=lambda kv: kv[0].lower()))

        now = time.time()
        hack_rows = []
        try:
            for hr in conn.execute(
                "SELECT * FROM hackathons ORDER BY deadline_ts IS NULL, deadline_ts"
            ).fetchall():
                d = dict(hr)
                if hackathons._keep(d, now):
                    hack_rows.append({
                        "id": d["id"],
                        "platform": d["platform"],
                        "title": d["title"],
                        "url": d["url"],
                        "date_text": d["date_text"] or "Dates not listed",
                        "mode": "Online" if d["online"] else (d["location"] or "In person"),
                        "prize": d["prize"] or "",
                    })
        except sqlite3.OperationalError:
            hack_rows = []

        return {
            "last_poll": _format_ts(last_ts),
            "counts": {
                "best_fit": len(best_fit),
                "all_roles": len(all_roles),
                "hackathons": len(hack_rows),
                "companies": sorted_companies,
            },
            "best_fit": best_fit,
            "all_roles": all_roles,
            "hackathons": hack_rows,
            "settings": cfg,
        }
    finally:
        conn.close()


def update_job_status(data_dir: Path, job_id: str, status: str) -> dict:
    if not job_id:
        raise ValueError("job_id is required")
    if status not in VALID_STATUSES:
        raise ValueError(f"invalid status: {status}")

    db_path = data_dir / "jobs.db"
    conn = _rw_connect(db_path)
    try:
        tracker.ensure_table(conn)
        now = time.time()
        conn.execute(
            """INSERT INTO applications (job_id, status, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(job_id) DO UPDATE SET
                   status = excluded.status,
                   updated_at = excluded.updated_at""",
            (job_id, status, now),
        )
        conn.commit()
        xlsx_updated = True
        xlsx_error = None
        try:
            tracker.export_xlsx(conn, data_dir / "jobs.xlsx")
        except PermissionError as exc:
            xlsx_updated = False
            xlsx_error = f"jobs.xlsx is open: {exc}"
        return {"ok": True, "job_id": job_id, "status": status, "xlsx_updated": xlsx_updated, "xlsx_error": xlsx_error}
    finally:
        conn.close()


def make_handler(data_dir: Path, ui_dir: Path):
    content_types = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass  # keep stdio quiet and low-overhead

        def _cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self._cors_headers()
            self.end_headers()

        def _send_json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self._cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            if path == "/api/data":
                try:
                    self._send_json(HTTPStatus.OK, fetch_dashboard_data(data_dir))
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            rel = "index.html" if path == "/" else path.lstrip("/")
            target = (ui_dir / rel).resolve()
            if not str(target).startswith(str(ui_dir.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return

            data = target.read_bytes()
            ctype = content_types.get(target.suffix, "application/octet-stream")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
                return

            if path == "/api/status":
                try:
                    res = update_job_status(
                        data_dir,
                        str(payload.get("job_id", "")),
                        str(payload.get("status", "")),
                    )
                    self._send_json(HTTPStatus.OK, res)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            if path == "/api/open":
                url = str(payload.get("url", "")).strip()
                if not url.startswith(("http://", "https://")):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid URL"})
                    return
                if sys.platform == "darwin":
                    subprocess.Popen(["open", url])
                else:
                    webbrowser.open(url)
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Job Notice Board local server")
    parser.add_argument("--port", type=int, default=int(os.environ.get("NOTICE_BOARD_PORT", DEFAULT_PORT)))
    parser.add_argument("--data-dir", default=None, help="Directory containing jobs.db and .env")
    args = parser.parse_args()

    data_dir = resolve_data_dir(args.data_dir)
    ui_dir = resolve_ui_dir()
    server = HTTPServer((HOST, args.port), make_handler(data_dir, ui_dir))
    print(f"Notice Board server listening on http://{HOST}:{args.port} (data: {data_dir})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
