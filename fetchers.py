import html
import time
from xml.etree import ElementTree

import httpx

TIMEOUT = 20
AMAZON_MAX_PAGES = 120   # 20 pages x 100 = up to 2000 postings per run
WORKDAY_PAGE_SIZE = 20  # Workday's maximum page size


def fetch_greenhouse(company: str, token: str) -> list[dict]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    resp = httpx.get(url, timeout=TIMEOUT)
    resp.raise_for_status()

    jobs = []
    for j in resp.json().get("jobs", []):
        jobs.append({
            "id": f"greenhouse:{token}:{j['id']}",
            "company": company,
            "title": j["title"],
            "location": (j.get("location") or {}).get("name"),
            "apply_url": j.get("absolute_url"),
            # Greenhouse returns HTML-escaped content, so unescape it.
            "description": html.unescape(j.get("content") or ""),
        })
    return jobs


def fetch_lever(company: str, token: str) -> list[dict]:
    url = f"https://api.lever.co/v0/postings/{token}?mode=json"
    resp = httpx.get(url, timeout=TIMEOUT)
    resp.raise_for_status()

    jobs = []
    for j in resp.json():
        categories = j.get("categories") or {}
        jobs.append({
            "id": f"lever:{token}:{j['id']}",
            "company": company,
            "title": j["text"],
            "location": categories.get("location"),
            "apply_url": j.get("applyUrl") or j.get("hostedUrl"),
            "description": j.get("descriptionPlain") or "",
        })
    return jobs


def fetch_ashby(company: str, token: str) -> list[dict]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{token}"
    resp = httpx.get(url, timeout=TIMEOUT)
    resp.raise_for_status()

    jobs = []
    for j in resp.json().get("jobs", []):
        jobs.append({
            "id": f"ashby:{token}:{j['id']}",
            "company": company,
            "title": j["title"],
            "location": j.get("location"),
            "apply_url": j.get("applyUrl") or j.get("jobUrl"),
            "description": j.get("descriptionPlain") or "",
        })
    return jobs


def fetch_smartrecruiters(company: str, token: str) -> list[dict]:
    base = f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
    jobs, offset = [], 0

    while True:
        resp = httpx.get(base, params={"limit": 100, "offset": offset}, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        content = data.get("content", [])

        for p in content:
            loc = p.get("location") or {}
            jobs.append({
                "id": f"smartrecruiters:{token}:{p['id']}",
                "company": company,
                "title": p["name"],
                "location": loc.get("fullLocation") or loc.get("city"),
                "apply_url": f"https://jobs.smartrecruiters.com/{token}/{p['id']}",
                "description": "",  # needs one extra request per posting; add if matching needs it
            })

        offset += len(content)
        if not content or offset >= data.get("totalFound", 0):
            break

    return jobs


def fetch_bamboohr(company: str, token: str) -> list[dict]:
    url = f"https://{token}.bamboohr.com/careers/list"
    resp = httpx.get(url, timeout=TIMEOUT)
    resp.raise_for_status()

    jobs = []
    for j in resp.json().get("result", []):
        loc = j.get("location") or {}
        location = ", ".join(p for p in [loc.get("city"), loc.get("state")] if p) or None
        jobs.append({
            "id": f"bamboohr:{token}:{j['id']}",
            "company": company,
            "title": j["jobOpeningName"],
            "location": location,
            "apply_url": f"https://{token}.bamboohr.com/careers/{j['id']}",
            "description": "",
        })
    return jobs


def fetch_personio(company: str, token: str) -> list[dict]:
    url = f"https://{token}.jobs.personio.de/xml"
    resp = httpx.get(url, timeout=TIMEOUT)
    resp.raise_for_status()

    root = ElementTree.fromstring(resp.content)
    jobs = []
    for p in root.findall("position"):
        pid = (p.findtext("id") or "").strip()
        jobs.append({
            "id": f"personio:{token}:{pid}",
            "company": company,
            "title": (p.findtext("name") or "").strip(),
            "location": (p.findtext("office") or "").strip() or None,
            "apply_url": f"https://{token}.jobs.personio.de/job/{pid}",
            "description": "",
        })
    return jobs


def fetch_recruitee(company: str, token: str) -> list[dict]:
    url = f"https://{token}.recruitee.com/api/offers/"
    resp = httpx.get(url, timeout=TIMEOUT)
    resp.raise_for_status()

    jobs = []
    for o in resp.json().get("offers", []):
        jobs.append({
            "id": f"recruitee:{token}:{o['id']}",
            "company": company,
            "title": o["title"],
            "location": o.get("location"),
            "apply_url": o.get("careers_url"),
            "description": html.unescape(o.get("description") or ""),
        })
    return jobs


WORKDAY_DELAY = 1.5      # seconds between page requests
WORKDAY_RETRIES = 4
WORKDAY_BACKOFF = 30     # seconds; doubles on each retry


def _workday_post(url: str, body: dict) -> dict:
    """POST with backoff on 429 and transient server errors."""
    delay = WORKDAY_BACKOFF
    for attempt in range(1, WORKDAY_RETRIES + 1):
        resp = httpx.post(url, json=body, timeout=TIMEOUT)
        if resp.status_code in (429, 500, 502, 503, 504):
            if attempt == WORKDAY_RETRIES:
                resp.raise_for_status()
            retry_after = resp.headers.get("Retry-After")
            wait = delay
            if retry_after and retry_after.isdigit():
                wait = max(delay, int(retry_after))
            time.sleep(wait)
            delay *= 2
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError("unreachable")


def fetch_workday(company: str, token: str) -> list[dict]:
    """token format: tenant/datacenter/site, e.g. pnc/wd5/External"""
    tenant, datacenter, site = token.split("/", 2)
    base = f"https://{tenant}.{datacenter}.myworkdayjobs.com"
    url = f"{base}/wday/cxs/{tenant}/{site}/jobs"

    jobs, offset = [], 0
    while True:
        body = {
            "appliedFacets": {},
            "limit": WORKDAY_PAGE_SIZE,
            "offset": offset,
            "searchText": "",
        }
        data = _workday_post(url, body)
        postings = data.get("jobPostings", [])

        for p in postings:
            path = p.get("externalPath", "")
            jobs.append({
                "id": f"workday:{token}:{path}",
                "company": company,
                "title": p.get("title", ""),
                "location": p.get("locationsText"),
                "apply_url": f"{base}/{site}{path}",
                "description": "",
            })

        offset += len(postings)
        if not postings or offset >= data.get("total", 0):
            break
        time.sleep(WORKDAY_DELAY)

    return jobs


import logging
import time

log = logging.getLogger("notice-board")

AMAZON_TIMEOUT = 60
AMAZON_RETRIES = 3


def fetch_amazon(company: str, token: str) -> list[dict]:
    url = "https://www.amazon.jobs/en/search.json"
    jobs, offset = [], 0

    for _ in range(AMAZON_MAX_PAGES):
        data = None
        for attempt in range(1, AMAZON_RETRIES + 1):
            try:
                resp = httpx.get(
                    url,
                    params={"result_limit": 100, "offset": offset},
                    timeout=AMAZON_TIMEOUT,
                )
                resp.raise_for_status()
                data = resp.json()
                break
            except httpx.HTTPError as exc:
                log.warning("Amazon offset=%d attempt %d/%d failed: %s",
                            offset, attempt, AMAZON_RETRIES, exc)
                time.sleep(5 * attempt)

        if data is None:
            # Keep what we have rather than discarding the whole run.
            log.error("Amazon: stopped at offset %d, keeping %d postings so far",
                      offset, len(jobs))
            break

        batch = data.get("jobs", [])
        for j in batch:
            job_id = j.get("id_icims") or j.get("id") or j.get("job_path")
            jobs.append({
                "id": f"amazon:{job_id}",
                "company": company,
                "title": j.get("title", ""),
                "location": j.get("location"),
                "apply_url": f"https://www.amazon.jobs{j.get('job_path', '')}",
                "description": j.get("description_short") or "",
            })

        offset += len(batch)
        if not batch or offset >= data.get("hits", 0):
            break

    return jobs


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "bamboohr": fetch_bamboohr,
    "personio": fetch_personio,
    "recruitee": fetch_recruitee,
    "workday": fetch_workday,
    "amazon": fetch_amazon,
}