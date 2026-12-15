import hashlib
import io
import json
from pathlib import Path

from notice_board import ROOT_DIR
from notice_board.settings import RESUME_PATH

CACHE_PATH = ROOT_DIR / "resume_cache.json"


class ResumeError(Exception):
    pass


def load_resume() -> tuple[str, str]:
    """Return (resume_text, sha256_of_file). Extracted text is cached by file hash."""
    if not RESUME_PATH:
        raise ResumeError("RESUME_PATH is not set in .env")

    path = Path(RESUME_PATH).expanduser()
    if not path.exists():
        raise ResumeError(f"resume file not found: {path}")

    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()

    cached = _read_cache()
    if cached.get("hash") == digest and cached.get("text"):
        return cached["text"], digest

    text = _extract(path, raw)
    if not text.strip():
        raise ResumeError(f"no text could be extracted from {path.name}")

    CACHE_PATH.write_text(json.dumps({"hash": digest, "text": text}), encoding="utf-8")
    return text, digest


def _extract(path: Path, raw: bytes) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if suffix in (".txt", ".md"):
        return raw.decode("utf-8", errors="replace")
    raise ResumeError(f"unsupported resume format: {suffix} (use .pdf, .txt or .md)")


def _read_cache() -> dict:
    if not CACHE_PATH.exists():
        return {}
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}