import json
import logging
import time

from llm import LLMError, chat_text, usage
from resume import ResumeError, load_resume
from settings import MATCH_THRESHOLD, MAX_MATCHES_PER_CYCLE, MODEL_DELAY

log = logging.getLogger("notice-board")

DESC_LIMIT = 6000

SYSTEM_PROMPT = """You are a strict technical recruiter. You compare one candidate's resume (a student graduating in 2027) with one job posting.

Rules:
- Determine eligibility first: eligible=true ONLY if the role is realistically open to a student graduating in 2027 (new grad, intern, or up to about 1 year of experience).
- Mark eligible=false for any role needing more than ~1 year of experience, or needing a core skill the resume clearly lacks in a way that makes the role unrealistic. Be strict: the user wants only good-fit roles.
- Score fit_score (0-100) on skills, domain, and seniority. Do not reward generic buzzwords. A score of 90+ should be rare, reserved for near-perfect fits.
- Use only facts stated in the resume. Never invent experience, skills, or credentials.
- If the description was truncated, judge only what is shown and do not penalize missing detail.
- Reply with one JSON object and nothing else. No prose, no code fences.

The JSON object must have exactly these keys:
{
  "eligible": true or false,
  "eligibility_reason": "one concise sentence explaining why eligible is true or false",
  "fit_score": integer from 0 to 100,
  "fit_summary": "one or two sentences",
  "gaps": ["requirements the resume does not show"],
  "prep_suggestions": ["up to 3 concrete items: a project to build, a topic to study, or an interview area"]
}"""

STRICT_SUFFIX = (
    "\n\nYour previous reply was not valid JSON. Reply with only the JSON object. "
    "No text before or after it, and no code fences."
)


def ensure_table(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS matches (
            job_id      TEXT PRIMARY KEY,
            resume_hash TEXT NOT NULL,
            score       INTEGER,
            result_json TEXT NOT NULL,
            scored_at   REAL NOT NULL
        );
        """
    )


def _cached(conn, job_id: str, resume_hash: str) -> dict | None:
    row = conn.execute(
        "SELECT result_json FROM matches WHERE job_id = ? AND resume_hash = ?",
        (job_id, resume_hash),
    ).fetchone()
    if not row:
        return None
    data = json.loads(row["result_json"])
    if "eligible" not in data:
        return None
    if "score" not in data and "fit_score" in data:
        data["score"] = data["fit_score"]
    return data


def _save(conn, job_id: str, resume_hash: str, result: dict) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO matches (job_id, resume_hash, score, result_json, scored_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (job_id, resume_hash, result["fit_score"], json.dumps(result), time.time()),
    )
    conn.commit()


def _as_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
    raise ValueError(f"invalid eligible value: {value!r}")


def _validate(raw: dict) -> dict:
    """Coerce the model's JSON into the stored shape. Raises if unusable."""
    eligible = _as_bool(raw["eligible"])
    fit_score = max(0, min(100, int(float(raw["fit_score"]))))
    return {
        "eligible": eligible,
        "eligibility_reason": str(raw.get("eligibility_reason", "")).strip(),
        "fit_score": fit_score,
        "score": fit_score,
        "fit_summary": str(raw.get("fit_summary", "")).strip(),
        "gaps": _as_list(raw.get("gaps")),
        "prep_suggestions": _as_list(raw.get("prep_suggestions"))[:3],
    }


def is_best_fit(result: dict, threshold: int = MATCH_THRESHOLD) -> bool:
    return bool(result.get("eligible") is True and result.get("fit_score", result.get("score", 0)) >= threshold)


def _parse(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end < start:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start : end + 1])


def _user_prompt(job: dict, resume_text: str) -> str:
    desc = job.get("description") or ""
    truncated = len(desc) > DESC_LIMIT
    desc = desc[:DESC_LIMIT]
    note = "\n[Description truncated to the first 6000 characters.]" if truncated else ""
    return (
        f"RESUME:\n{resume_text}\n\n"
        f"JOB POSTING:\n"
        f"Company: {job['company']}\n"
        f"Title: {job['title']}\n"
        f"Location: {job.get('location') or 'not stated'}\n"
        f"Description:\n{desc}{note}"
    )


def _score_one(job: dict, resume_text: str) -> dict:
    prompt = _user_prompt(job, resume_text)
    text = chat_text(SYSTEM_PROMPT, prompt)
    try:
        return _validate(_parse(text))
    except (ValueError, TypeError, KeyError):
        if not text.strip():
            # Empty reply usually means the output budget ran out; a retry won't fix it.
            raise ValueError("empty reply (output budget likely exhausted)")
        log.warning("%s — %s: reply was not valid JSON, retrying once", job["company"], job["title"])
        time.sleep(MODEL_DELAY)
        return _validate(_parse(chat_text(SYSTEM_PROMPT + STRICT_SUFFIX, prompt)))


def score_jobs(conn, jobs: list[dict], force: bool = False) -> list[dict]:
    """Return jobs merged with their match result. Scores only uncached jobs, up to the per-cycle cap.

    Jobs that fail are logged and left out, so the next cycle retries them.
    """
    try:
        resume_text, resume_hash = load_resume()
    except ResumeError as exc:
        log.error("Matching skipped: %s", exc)
        return []

    results, pending = [], []
    cached_count = 0
    for job in jobs:
        cached = None if force else _cached(conn, job["id"], resume_hash)
        if cached:
            results.append({**job, **cached})
            cached_count += 1
        else:
            pending.append(job)

    to_score = pending[:MAX_MATCHES_PER_CYCLE]
    left = len(pending) - len(to_score)
    if pending:
        log.info("Scoring %d of %d unscored postings this cycle; %d left for later cycles",
                 len(to_score), len(pending), left)

    calls_before, tokens_before = usage["calls"], usage["tokens"]
    scored_count = 0

    for i, job in enumerate(to_score):
        try:
            result = _score_one(job, resume_text)
        except (LLMError, ValueError, KeyError, TypeError) as exc:
            log.error("%s — %s: scoring failed, will retry next cycle: %s",
                      job["company"], job["title"], exc)
            continue

        _save(conn, job["id"], resume_hash, result)
        results.append({**job, **result})
        scored_count += 1

        if i < len(to_score) - 1:
            time.sleep(MODEL_DELAY)

    eligible_count = sum(1 for r in results if r.get("eligible") is True)
    best_fit_count = sum(1 for r in results if is_best_fit(r))
    model_calls = usage["calls"] - calls_before
    tokens_used = usage["tokens"] - tokens_before

    log.info(
        "Stage B summary: stage_a=%d cached=%d scored=%d eligible=%d best_fit=%d model_calls=%d tokens=%d",
        len(jobs), cached_count, scored_count, eligible_count, best_fit_count, model_calls, tokens_used,
    )
    return results