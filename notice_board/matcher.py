from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import logging
import time

from notice_board import nexus
from notice_board.llm import LLMError, chat_text, usage
from notice_board.resume import ResumeError, load_resume
from notice_board.settings import (
    MATCH_THRESHOLD,
    MAX_MATCHES_PER_CYCLE,
    MODEL_DELAY,
    NEXUS_MIN_SCORE,
    SCORE_WORKERS,
)

log = logging.getLogger("notice-board")

DESC_LIMIT = 6000

SYSTEM_PROMPT = """You are a strict technical recruiter. You compare one candidate's resume (a student graduating in 2027) with one job posting.

Rules:
- Determine eligibility first: eligible=true ONLY if the role is realistically open to a student graduating in 2027 (new grad, intern, or up to about 1 year of experience) based in India or Europe/Scandinavia (or open to visa sponsorship).
- Mark eligible=false for any role needing more than ~1 year of experience, requiring US citizenship / permanent residency / security clearance / no visa sponsorship, or needing a core skill the resume clearly lacks in a way that makes the role unrealistic. Be strict: the user wants only good-fit roles.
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
            job_id       TEXT PRIMARY KEY,
            resume_hash  TEXT NOT NULL,
            score        INTEGER,
            result_json  TEXT NOT NULL,
            scored_at    REAL NOT NULL,
            content_hash TEXT
        );
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(matches)").fetchall()}
    if "content_hash" not in cols:
        conn.execute("ALTER TABLE matches ADD COLUMN content_hash TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_matches_content_resume ON matches(content_hash, resume_hash)"
    )
    conn.commit()


def _job_content_hash(job: dict) -> str:
    raw = "|".join([
        job.get("company") or "",
        job.get("title") or "",
        job.get("description") or "",
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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


def _cached_by_content(conn, content_hash: str, resume_hash: str) -> dict | None:
    row = conn.execute(
        "SELECT result_json FROM matches WHERE content_hash = ? AND resume_hash = ? LIMIT 1",
        (content_hash, resume_hash),
    ).fetchone()
    if not row:
        return None
    data = json.loads(row["result_json"])
    if "eligible" not in data:
        return None
    if "score" not in data and "fit_score" in data:
        data["score"] = data["fit_score"]
    return data


def _save(conn, job_id: str, resume_hash: str, result: dict, content_hash: str | None = None) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO matches (job_id, resume_hash, score, result_json, scored_at, content_hash) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (job_id, resume_hash, result["fit_score"], json.dumps(result), time.time(), content_hash),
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
    """Return jobs merged with their match result.

    Uses:
    1. (job_id, resume_hash) cache, then (content_hash, resume_hash) dedup cache.
    2. Local skill-graph nexus pre-scorer (<1ms) to drop distant/unrelated stacks before LLM calls.
    3. ThreadPoolExecutor(max_workers=SCORE_WORKERS) for remaining unique postings; all SQLite I/O on main thread.
    """
    t0 = time.monotonic()
    try:
        resume_text, resume_hash = load_resume()
    except ResumeError as exc:
        log.error("Matching skipped: %s", exc)
        return []

    nexus_dist = nexus.compute_nexus_distances(resume_text)
    results: list[dict] = []
    pending_by_hash: dict[str, list[tuple[dict, int]]] = {}
    cached_count = 0
    dedup_cached = 0
    nexus_dropped = 0

    for job in jobs:
        chash = _job_content_hash(job)
        cached = None if force else _cached(conn, job["id"], resume_hash)
        if cached:
            results.append({**job, **cached})
            cached_count += 1
            continue

        if not force:
            dedup = _cached_by_content(conn, chash, resume_hash)
            if dedup:
                _save(conn, job["id"], resume_hash, dedup, chash)
                results.append({**job, **dedup})
                dedup_cached += 1
                continue

        n_score, n_reason = nexus.score_job(job, nexus_dist)
        if n_score < NEXUS_MIN_SCORE:
            rejected = {
                "eligible": False,
                "eligibility_reason": f"Skill-graph nexus filter ({n_score}/100 < {NEXUS_MIN_SCORE}): {n_reason}",
                "fit_score": n_score,
                "score": n_score,
                "fit_summary": f"Filtered locally by skill-graph nexus distance ({n_reason}).",
                "gaps": [],
                "prep_suggestions": [],
            }
            _save(conn, job["id"], resume_hash, rejected, chash)
            results.append({**job, **rejected})
            nexus_dropped += 1
            continue

        pending_by_hash.setdefault(chash, []).append((job, n_score))

    # Prioritise highest nexus-score groups first so closest matches get scored first.
    ranked_groups = sorted(
        pending_by_hash.items(),
        key=lambda kv: max(s for _, s in kv[1]),
        reverse=True,
    )
    to_score_groups = ranked_groups[:MAX_MATCHES_PER_CYCLE]
    left_groups = len(ranked_groups) - len(to_score_groups)
    unscored_total = sum(len(g) for g in pending_by_hash.values())

    log.info(
        "Stage B cap: MAX_MATCHES_PER_CYCLE=%d, SCORE_WORKERS=%d, NEXUS_MIN_SCORE=%d "
        "(stage_a=%d, cached=%d, dedup_cached=%d, nexus_dropped=%d, unscored=%d, unique=%d)",
        MAX_MATCHES_PER_CYCLE, SCORE_WORKERS, NEXUS_MIN_SCORE,
        len(jobs), cached_count, dedup_cached, nexus_dropped, unscored_total, len(ranked_groups),
    )
    if ranked_groups:
        log.info("Scoring %d unique posting(s) this cycle; %d unique group(s) left for later cycles",
                 len(to_score_groups), left_groups)

    calls_before, tokens_before = usage["calls"], usage["tokens"]
    scored_count = 0
    scored_groups: list[tuple[str, list[tuple[dict, int]], dict]] = []

    if to_score_groups:
        workers = max(1, SCORE_WORKERS)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_to_group = {
                pool.submit(_score_one, group[0][0], resume_text): (chash, group)
                for chash, group in to_score_groups
            }
            for fut in as_completed(future_to_group):
                chash, group = future_to_group[fut]
                rep = group[0][0]
                try:
                    result = fut.result()
                except Exception as exc:
                    log.warning("%s — %s: scoring failed, skipping: %s",
                                rep["company"], rep["title"], exc)
                    continue
                scored_groups.append((chash, group, result))

        # All SQLite writes happen on the main thread; apply result to all duplicates in group.
        for chash, group, result in scored_groups:
            for job, _ in group:
                _save(conn, job["id"], resume_hash, result, chash)
                results.append({**job, **result})
                scored_count += 1

    total_time = time.monotonic() - t0
    eligible_count = sum(1 for r in results if r.get("eligible") is True)
    best_fit_count = sum(1 for r in results if is_best_fit(r))
    model_calls = usage["calls"] - calls_before
    tokens_used = usage["tokens"] - tokens_before
    avg_sec_per_call = (total_time / model_calls) if model_calls else 0.0

    log.info(
        "Stage B summary: stage_a=%d cached=%d dedup_cached=%d nexus_dropped=%d sent=%d scored=%d "
        "eligible=%d best_fit=%d model_calls=%d avg_sec_per_call=%.2f total_sec=%.2f tokens=%d",
        len(jobs), cached_count, dedup_cached, nexus_dropped, len(to_score_groups), scored_count,
        eligible_count, best_fit_count, model_calls, avg_sec_per_call, total_time, tokens_used,
    )
    return results