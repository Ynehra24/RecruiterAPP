import html
import json
import logging
import re
import time
from xml.etree import ElementTree

import httpx

log = logging.getLogger("notice-board")

TIMEOUT = 20
AMAZON_MAX_PAGES = 120   # 120 pages x 100 = up to 12000 postings per run
AMAZON_TIMEOUT = 60
AMAZON_RETRIES = 3
WORKDAY_PAGE_SIZE = 20   # Workday's maximum page size
WORKDAY_DELAY = 1.5      # seconds between page requests
WORKDAY_RETRIES = 4
WORKDAY_BACKOFF = 30     # seconds; doubles on each retry
BIG_TECH_MAX_PAGES = 20  # 20 x 100 = up to 2000 postings per run

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}

_XSSI_PREFIX_RE = re.compile(r"^(?:\)\]\}'\s*,?\s*|while\s*\(\s*1\s*\)\s*;?\s*|for\s*\(\s*;\s*;\s*\)\s*;?\s*)")
_JSONP_RE = re.compile(r"^[a-zA-Z_$][\w$.]*\s*\((.*)\)\s*;?\s*$", re.DOTALL)
_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_JSONLD_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)


def parse_json_resilient(text: str):
    """Parse JSON even when wrapped in BOM, anti-XSSI prefixes, JSONP, or HTML."""
    cleaned = text.lstrip("\ufeff \t\r\n")
    cleaned = _XSSI_PREFIX_RE.sub("", cleaned, count=1).strip()

    try:
        return json.loads(cleaned)
    except ValueError:
        pass

    jsonp_match = _JSONP_RE.match(cleaned)
    if jsonp_match:
        try:
            return json.loads(jsonp_match.group(1))
        except ValueError:
            pass

    next_match = _NEXT_DATA_RE.search(cleaned)
    if next_match:
        try:
            return json.loads(html.unescape(next_match.group(1)))
        except ValueError:
            pass

    ld_items = []
    for m in _JSONLD_RE.finditer(cleaned):
        try:
            parsed = json.loads(html.unescape(m.group(1)))
            if isinstance(parsed, list):
                ld_items.extend(parsed)
            else:
                ld_items.append(parsed)
        except ValueError:
            continue
    if ld_items:
        return {"jsonld": ld_items}

    raise ValueError("Response is not valid JSON or supported embedded JSON")


def _get_json_resilient(
    url: str,
    *,
    method: str = "GET",
    params: dict | None = None,
    json_body: dict | None = None,
    headers: dict | None = None,
    timeout: int = TIMEOUT,
    retries: int = 2,
):
    merged_headers = {**DEFAULT_HEADERS, **(headers or {})}
    delay = 2
    last_exc: Exception | None = None

    for attempt in range(1, retries + 2):
        try:
            if method.upper() == "POST":
                resp = httpx.post(
                    url,
                    params=params,
                    json=json_body,
                    headers=merged_headers,
                    timeout=timeout,
                    follow_redirects=True,
                )
            else:
                resp = httpx.get(
                    url,
                    params=params,
                    headers=merged_headers,
                    timeout=timeout,
                    follow_redirects=True,
                )

            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt > retries:
                    resp.raise_for_status()
                retry_after = resp.headers.get("Retry-After")
                wait = int(retry_after) if retry_after and retry_after.isdigit() else delay
                time.sleep(min(wait, 30))
                delay *= 2
                continue

            resp.raise_for_status()
            try:
                return resp.json()
            except ValueError:
                return parse_json_resilient(resp.text)
        except (httpx.HTTPError, ValueError) as exc:
            last_exc = exc
            if attempt > retries:
                raise
            time.sleep(delay)
            delay *= 2

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("unreachable")


def fetch_greenhouse(company: str, token: str) -> list[dict]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    data = _get_json_resilient(url)

    jobs = []
    for j in data.get("jobs", []):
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
    data = _get_json_resilient(url)

    jobs = []
    for j in data:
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
    data = _get_json_resilient(url)

    jobs = []
    for j in data.get("jobs", []):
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
        data = _get_json_resilient(base, params={"limit": 100, "offset": offset})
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
    data = _get_json_resilient(url)

    jobs = []
    for j in data.get("result", []):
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
    """Fetch Personio XML feed (supports .de and .com domains)."""
    last_exc: Exception | None = None
    for domain in ("personio.de", "personio.com"):
        url = f"https://{token}.jobs.{domain}/xml"
        try:
            resp = httpx.get(url, headers=DEFAULT_HEADERS, timeout=TIMEOUT, follow_redirects=True)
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
                    "apply_url": f"https://{token}.jobs.{domain}/job/{pid}",
                    "description": "",
                })
            return jobs
        except (httpx.HTTPError, ElementTree.ParseError) as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    return []


def fetch_recruitee(company: str, token: str) -> list[dict]:
    url = f"https://{token}.recruitee.com/api/offers/"
    data = _get_json_resilient(url)

    jobs = []
    for o in data.get("offers", []):
        jobs.append({
            "id": f"recruitee:{token}:{o['id']}",
            "company": company,
            "title": o["title"],
            "location": o.get("location"),
            "apply_url": o.get("careers_url"),
            "description": html.unescape(o.get("description") or ""),
        })
    return jobs


def fetch_workable(company: str, token: str) -> list[dict]:
    """Fetch Workable via v1 widget JSON, falling back to v3 POST search JSON."""
    v1_url = f"https://apply.workable.com/api/v1/widget/accounts/{token}"
    try:
        data = _get_json_resilient(v1_url, retries=1)
        raw_jobs = data.get("jobs") or []
        if raw_jobs:
            jobs = []
            for j in raw_jobs:
                shortcode = j.get("shortcode") or j.get("id")
                loc_parts = [j.get("city"), j.get("state"), j.get("country")]
                location = ", ".join(p for p in loc_parts if p) or j.get("location")
                jobs.append({
                    "id": f"workable:{token}:{shortcode}",
                    "company": company,
                    "title": j.get("title", ""),
                    "location": location,
                    "apply_url": j.get("url") or f"https://apply.workable.com/{token}/j/{shortcode}/",
                    "description": "",
                })
            return jobs
    except (httpx.HTTPError, ValueError):
        pass

    v3_url = f"https://apply.workable.com/api/v3/accounts/{token}/jobs"
    jobs = []
    next_token = None
    for _ in range(20):
        body: dict = {"query": "", "location": [], "department": [], "worktype": []}
        if next_token:
            body["token"] = next_token
        data = _get_json_resilient(v3_url, method="POST", json_body=body)
        for j in data.get("results", []):
            shortcode = j.get("shortcode") or j.get("id")
            loc = j.get("location") or {}
            if isinstance(loc, dict):
                location = ", ".join(p for p in [loc.get("city"), loc.get("region"), loc.get("country")] if p) or None
            else:
                location = str(loc) if loc else None
            jobs.append({
                "id": f"workable:{token}:{shortcode}",
                "company": company,
                "title": j.get("title", ""),
                "location": location,
                "apply_url": f"https://apply.workable.com/{token}/j/{shortcode}/",
                "description": "",
            })
        next_token = data.get("nextPage")
        if not next_token:
            break
    return jobs


def fetch_teamtailor(company: str, token: str) -> list[dict]:
    """Fetch Teamtailor via /jobs.rss XML feed (widely used in Scandinavia & Europe)."""
    rss_url = f"https://{token}.teamtailor.com/jobs.rss"
    resp = httpx.get(rss_url, headers=DEFAULT_HEADERS, timeout=TIMEOUT, follow_redirects=True)
    resp.raise_for_status()
    root = ElementTree.fromstring(resp.content)
    channel = root.find("channel")
    items = channel.findall("item") if channel is not None else root.findall(".//item")

    jobs = []
    for item in items:
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link).strip()
        title = (item.findtext("title") or "").strip()
        desc = html.unescape((item.findtext("description") or "").strip())

        # Teamtailor RSS often includes <tt:location> or <location>
        location = None
        for child in item:
            tag = child.tag.split("}")[-1].lower()
            if tag == "location" and child.text:
                location = child.text.strip()
                break
        if not location:
            # Fallback: look for "Location:" or common city in description
            m = re.search(r"Location:\s*([^<\n]+)", desc, re.IGNORECASE)
            if m:
                location = m.group(1).strip()

        jobs.append({
            "id": f"teamtailor:{token}:{guid}",
            "company": company,
            "title": title,
            "location": location,
            "apply_url": link,
            "description": desc,
        })
    return jobs


def fetch_pinpoint(company: str, token: str) -> list[dict]:
    url = f"https://{token}.pinpointhq.com/postings.json"
    data = _get_json_resilient(url)
    raw = data.get("data", []) if isinstance(data, dict) else data
    jobs = []
    for j in raw:
        loc = j.get("location") or {}
        location = loc.get("name") if isinstance(loc, dict) else loc
        jobs.append({
            "id": f"pinpoint:{token}:{j['id']}",
            "company": company,
            "title": j.get("title", ""),
            "location": location,
            "apply_url": j.get("url"),
            "description": html.unescape(j.get("description") or ""),
        })
    return jobs


def fetch_rippling(company: str, token: str) -> list[dict]:
    url = f"https://api.rippling.com/platform/api/ats/v1/board/{token}/jobs"
    data = _get_json_resilient(url)
    raw = data if isinstance(data, list) else data.get("jobs", [])
    jobs = []
    for j in raw:
        loc = j.get("workLocation") or {}
        location = loc.get("label") if isinstance(loc, dict) else j.get("location")
        jobs.append({
            "id": f"rippling:{token}:{j.get('uuid') or j.get('id')}",
            "company": company,
            "title": j.get("name") or j.get("title", ""),
            "location": location,
            "apply_url": j.get("url"),
            "description": "",
        })
    return jobs


def fetch_dover(company: str, token: str) -> list[dict]:
    url = f"https://app.dover.com/api/v1/careers-page/{token}/jobs"
    data = _get_json_resilient(url)
    raw = data.get("results", []) if isinstance(data, dict) else data
    jobs = []
    for j in raw:
        locs = j.get("locations") or []
        if isinstance(locs, list) and locs:
            first = locs[0]
            location = first.get("name") if isinstance(first, dict) else str(first)
        else:
            location = j.get("location")
        jid = j.get("id")
        jobs.append({
            "id": f"dover:{token}:{jid}",
            "company": company,
            "title": j.get("title", ""),
            "location": location,
            "apply_url": j.get("apply_url") or f"https://app.dover.com/apply/{token}/{jid}",
            "description": "",
        })
    return jobs


def fetch_eightfold(company: str, token: str) -> list[dict]:
    """token format: host/domain, e.g. paypal.eightfold.ai/paypal.com"""
    host, domain = token.split("/", 1)
    url = f"https://{host}/api/apply/v2/jobs"
    jobs, start = [], 0
    for _ in range(10):
        data = _get_json_resilient(url, params={"domain": domain, "start": start, "num": 50})
        positions = data.get("positions", [])
        if not positions:
            break
        for p in positions:
            pid = p.get("id") or p.get("display_job_id")
            locs = p.get("locations") or []
            location = p.get("location") or (locs[0] if locs else None)
            jobs.append({
                "id": f"eightfold:{token}:{pid}",
                "company": company,
                "title": p.get("name", ""),
                "location": location,
                "apply_url": p.get("canonicalPositionUrl") or f"https://{host}/careers/job/{pid}",
                "description": html.unescape(p.get("job_description") or ""),
            })
        start += len(positions)
        if start >= data.get("count", 0):
            break
    return jobs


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


def fetch_amazon(company: str, token: str) -> list[dict]:
    url = "https://www.amazon.jobs/en/search.json"
    jobs, offset = [], 0

    for _ in range(AMAZON_MAX_PAGES):
        data = None
        for attempt in range(1, AMAZON_RETRIES + 1):
            try:
                data = _get_json_resilient(
                    url,
                    params={"result_limit": 100, "offset": offset},
                    timeout=AMAZON_TIMEOUT,
                    retries=0,
                )
                break
            except (httpx.HTTPError, ValueError) as exc:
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


def fetch_microsoft(company: str, token: str) -> list[dict]:
    url = "https://gcsservices.careers.microsoft.com/search/api/v1/search"
    jobs = []
    for page in range(1, BIG_TECH_MAX_PAGES + 1):
        data = _get_json_resilient(url, params={"q": "", "l": "en_us", "pg": page, "pgSz": 100})
        result = (data.get("operationResult") or {}).get("result") or {}
        batch = result.get("jobs") or []
        if not batch:
            break
        for j in batch:
            jid = j.get("jobId")
            props = j.get("properties") or {}
            locs = props.get("locations") or []
            location = props.get("primaryLocation") or (locs[0] if locs else None)
            jobs.append({
                "id": f"microsoft:{jid}",
                "company": company,
                "title": j.get("title", ""),
                "location": location,
                "apply_url": f"https://jobs.careers.microsoft.com/global/en/job/{jid}",
                "description": html.unescape(props.get("description") or ""),
            })
        if len(jobs) >= result.get("totalJobs", 0):
            break
    return jobs


def fetch_google(company: str, token: str) -> list[dict]:
    url = "https://careers.google.com/api/v3/search/"
    jobs = []
    for page in range(1, BIG_TECH_MAX_PAGES + 1):
        data = _get_json_resilient(url, params={"page": page, "page_size": 100})
        batch = data.get("jobs") or []
        if not batch:
            break
        for j in batch:
            jid = j.get("id")
            locs = j.get("locations") or []
            location = ", ".join(
                p for p in [locs[0].get("display"), locs[0].get("country")] if p
            ) if locs and isinstance(locs[0], dict) else None
            jobs.append({
                "id": f"google:{jid}",
                "company": company,
                "title": j.get("title", ""),
                "location": location,
                "apply_url": j.get("apply_url") or f"https://www.google.com/about/careers/applications/jobs/results/{jid}",
                "description": html.unescape(j.get("description") or ""),
            })
        if len(jobs) >= data.get("count", 0):
            break
    return jobs


def fetch_apple(company: str, token: str) -> list[dict]:
    url = "https://jobs.apple.com/api/v1/search"
    jobs = []
    for page in range(1, BIG_TECH_MAX_PAGES + 1):
        data = _get_json_resilient(
            url,
            method="POST",
            json_body={"query": "", "filters": {}, "page": page, "locale": "en-us", "sort": "relevance"},
        )
        results = (data.get("res") or data).get("searchResults") or []
        if not results:
            break
        for j in results:
            jid = j.get("positionId") or j.get("id")
            locs = j.get("locations") or []
            location = locs[0].get("name") if locs and isinstance(locs[0], dict) else None
            jobs.append({
                "id": f"apple:{jid}",
                "company": company,
                "title": j.get("postingTitle") or j.get("title", ""),
                "location": location,
                "apply_url": f"https://jobs.apple.com/en-us/details/{jid}",
                "description": j.get("jobSummary") or "",
            })
        if len(jobs) >= data.get("totalRecords", 0):
            break
    return jobs


def _dig(obj, dotted_path: str):
    cur = obj
    for part in dotted_path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _extract_location(item: dict) -> str | None:
    for key in ("location", "locationName", "city", "office", "workplace"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            parts = [val.get("name"), val.get("city"), val.get("country"), val.get("display")]
            joined = ", ".join(str(p).strip() for p in parts if p)
            if joined:
                return joined
    locs = item.get("locations")
    if isinstance(locs, list) and locs:
        first = locs[0]
        if isinstance(first, str):
            return first
        if isinstance(first, dict):
            return first.get("name") or first.get("display") or first.get("city")
    return None


def fetch_json_feed(company: str, token: str) -> list[dict]:
    """
    Generic resilient .json job board fetcher.
    token format: '<url>' or '<url>|<dotted.jobs.key>'
    Handles BOM, anti-XSSI prefixes, JSONP, text/plain JSON, and embedded JSON-LD/__NEXT_DATA__.
    """
    if "|" in token:
        url, jobs_key = token.split("|", 1)
    else:
        url, jobs_key = token, ""

    data = _get_json_resilient(url)

    raw_items = None
    if jobs_key:
        raw_items = _dig(data, jobs_key)
    elif isinstance(data, list):
        raw_items = data
    elif isinstance(data, dict):
        for candidate_key in ("jobs", "postings", "positions", "offers", "data", "results", "items", "jsonld"):
            val = data.get(candidate_key)
            if isinstance(val, list):
                raw_items = val
                break

    if not isinstance(raw_items, list):
        return []

    jobs = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        title = item.get("title") or item.get("name") or item.get("jobTitle") or item.get("position") or ""
        if not title:
            continue
        jid = item.get("id") or item.get("job_id") or item.get("slug") or item.get("reqId") or idx
        apply_url = (
            item.get("apply_url")
            or item.get("applyUrl")
            or item.get("url")
            or item.get("hostedUrl")
            or item.get("absolute_url")
        )
        desc = item.get("description") or item.get("descriptionPlain") or item.get("content") or item.get("summary") or ""
        jobs.append({
            "id": f"json_feed:{company}:{jid}",
            "company": company,
            "title": str(title),
            "location": _extract_location(item),
            "apply_url": apply_url,
            "description": html.unescape(str(desc)),
        })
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
    "workable": fetch_workable,
    "teamtailor": fetch_teamtailor,
    "pinpoint": fetch_pinpoint,
    "rippling": fetch_rippling,
    "dover": fetch_dover,
    "eightfold": fetch_eightfold,
    "amazon": fetch_amazon,
    "microsoft": fetch_microsoft,
    "google": fetch_google,
    "apple": fetch_apple,
    "json_feed": fetch_json_feed,
}
