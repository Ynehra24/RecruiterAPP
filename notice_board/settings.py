import os
from pathlib import Path

from dotenv import load_dotenv

from notice_board import ROOT_DIR

load_dotenv(ROOT_DIR / ".env")


def _int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, default))
    except ValueError:
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, default))
    except ValueError:
        return default


# LLM
NVIDIA_API_KEY = os.environ.get("NVIDIA_API_KEY", "").strip()
NVIDIA_MODEL = os.environ.get("NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b").strip()

# Resume
RESUME_PATH = os.environ.get("RESUME_PATH", "").strip()

# Email
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = _int("SMTP_PORT", 587)
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
# Gmail shows app passwords with spaces. Remove them so the login works.
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "").replace(" ", "").strip()
ALERT_TO = os.environ.get("ALERT_TO", "").strip()

# Matching and alert limits
MATCH_THRESHOLD = _int("MATCH_THRESHOLD", 70)
MAX_MATCHES_PER_CYCLE = _int("MAX_MATCHES_PER_CYCLE", 50)
SCORE_WORKERS = _int("SCORE_WORKERS", 4)
NEXUS_MIN_SCORE = _int("NEXUS_MIN_SCORE", 35)
MAX_ALERT_ITEMS = _int("MAX_ALERT_ITEMS", 25)
MODEL_DELAY = _float("MODEL_DELAY", 1.0)
INCLUDE_US_ROLES = os.environ.get("INCLUDE_US_ROLES", "").strip().lower() in ("1", "true", "yes")
INCLUDE_EUROPE_ROLES = os.environ.get("INCLUDE_EUROPE_ROLES", "true").strip().lower() in ("1", "true", "yes")

# Optional job board sources (failures do not count as pipeline errors)
_raw_optional = os.environ.get("OPTIONAL_SOURCES", "Medtronic")
OPTIONAL_SOURCES = {s.strip() for s in _raw_optional.split(",") if s.strip()}

# Hackathon copy block (used to fill in registration forms)
HACK_NAME = os.environ.get("HACK_NAME", "").strip()
HACK_EMAIL = os.environ.get("HACK_EMAIL", "").strip()
HACK_GITHUB = os.environ.get("HACK_GITHUB", "").strip()
HACK_LINKEDIN = os.environ.get("HACK_LINKEDIN", "").strip()
HACK_TEAM = os.environ.get("HACK_TEAM", "").strip()
HACK_PITCH = os.environ.get("HACK_PITCH", "").strip()