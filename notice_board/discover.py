"""
Find job board tokens for a list of companies and write them into config.py.

Run from the notice_board folder:
    python discover.py            # probe companies not already in config.py
    python discover.py --refresh  # re-probe everything in SEED

A board only counts as found if it returns at least one posting.
Read-only requests only.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from xml.etree import ElementTree

import httpx

CONFIG_PATH = Path(__file__).parent / "config.py"
TIMEOUT = 10
DELAY_SECONDS = 0.05  # be polite to public endpoints

SEED = [
    # ---- India HQ / India-heavy tech ----
    "Freshworks", "Razorpay", "Zerodha", "CRED", "Swiggy", "Zomato", "Meesho",
    "PhonePe", "Groww", "Postman", "Chargebee", "Druva", "Sprinklr", "Flipkart",
    "Ola", "Dream11", "Unacademy", "Lenskart", "Nykaa", "PhysicsWallah", "Zepto",
    "Rapido", "Sarvam AI", "Krutrim", "Yellow.ai", "Observe.AI", "Instamojo",
    "Mindtickle", "Icertis", "Innovaccer", "Hasura", "BrowserStack", "Atlan",
    "Sprinto", "InMobi", "Tekion", "Ather Energy", "Ultrahuman", "Fractal Analytics",
    "LatentView Analytics", "Mu Sigma", "Infosys", "Wipro", "HCLTech", "Tech Mahindra",
    "Paytm", "Delhivery", "Udaan", "ShareChat", "Glance", "MoEngage", "CleverTap",
    "Gupshup", "Darwinbox", "Whatfix", "HighRadius", "CommerceIQ", "Hevo Data",
    "Scrut", "Cars24", "Spinny", "Urban Company", "Policybazaar", "Pine Labs",
    "Juspay", "Cashfree", "Setu", "Fi Money", "Jupiter", "Slice", "Plum",
    "Khatabook", "Shadowfax", "Porter", "Shipsy", "FarEye", "Locus",
    "Uniphore", "Haptik", "Kore.ai", "Amagi", "Kissflow", "Zoho", "Kula",
    "Perfios", "Acko", "Digit Insurance", "Pristyn Care", "Cult.fit", "MPL",
    "CoinDCX", "CoinSwitch", "Polygon", "DeHaat", "Ninjacart", "Zetwerk",
    "Moglix", "OfBusiness", "Infra.Market", "NoBroker", "Livspace", "Oyo",
    "MakeMyTrip", "ClearTax", "Signzy", "Bureau", "HyperVerge", "Niyo",
    "FamPay", "Smallcase", "Upstox", "Angel One", "Darwinbox",

    # ---- Global MNCs with major India + Europe engineering hubs ----
    "Amazon", "Google", "Microsoft", "Apple", "Meta", "NVIDIA",
    "Atlassian", "Databricks", "Snowflake", "Confluent", "Rubrik", "Cohesity",
    "Nutanix", "CrowdStrike", "Palo Alto Networks", "ServiceNow", "Adobe",
    "Salesforce", "Uber", "Intuit", "Cisco", "PayPal", "Mastercard", "Visa",
    "Goldman Sachs", "JPMorgan", "Qualcomm", "ARM", "SAP",

    # ---- Scandinavia & Nordics (Primary Europe) ----
    # Sweden
    "Spotify", "Klarna", "King", "Mojang", "Truecaller", "Sinch", "Kry",
    "Voi", "Epidemic Sound", "Einride", "Sana Labs", "Lovable", "Recorded Future",
    "Tink", "Trustly", "Polestar", "Volvo Cars", "Ericsson", "Meltwater",
    "Mentimeter", "Funnel", "Detectify", "Tibber", "Storytel", "Paradox Interactive",
    # Denmark
    "Pleo", "Too Good To Go", "Unity", "Templafy", "Corti", "Podimo",
    "Lunar", "Shape", "Veo", "Maersk", "Trustpilot", "Zendesk",
    # Norway
    "Kahoot", "Oda", "Remarkable", "Cognite", "Dune Analytics", "Gelato",
    "Sanity", "Whereby", "AutoStore", "Schibsted", "Vipps",
    # Finland
    "Wolt", "Supercell", "Rovio", "Oura", "Aiven", "Smartly.io",
    "RELEX Solutions", "Iceye", "Varjo", "Nokia", "Silo AI",

    # ---- Broader Europe ----
    "Mistral AI", "Hugging Face", "DeepL", "Celonis", "N26", "Personio",
    "Helsing", "Zalando", "Delivery Hero", "Adyen", "Booking.com", "Revolut",
    "Monzo", "Wise", "Deliveroo", "Checkout.com", "Wayve", "Synthesia",
    "ElevenLabs", "JetBrains", "Bolt", "Pipedrive", "Glovo", "BlaBlaCar",
    "Alan", "Qonto", "Doctolib", "Contentsquare", "Aircall", "Dataiku",

    # ---- Pittsburgh, PA ----
    "Duolingo", "Aurora Innovation", "Skild AI", "Gecko Robotics", "Petuum",
    "Near Earth Autonomy", "Ansys", "Highmark", "Kraft Heinz", "Wabtec", "PPG",
    "PNC", "Black Box",

    # ---- Minnesota ----
    "Jamf", "SPS Commerce", "Sezzle", "Ceridian", "Calabrio", "Target",
    "UnitedHealth Group", "Best Buy", "Medtronic", "3M", "Cargill", "Ecolab",
    "Polaris", "Ameriprise Financial",

    # ---- South Carolina ----
    "Blackbaud", "Benefitfocus", "Sonoco", "Michelin North America",
    "Prisma Health", "Boeing South Carolina",
]

# Slug guesses for companies whose board name doesn't match their name.
OVERRIDES = {
    "Zomato": ["zomato", "eternal"],
    "Sarvam AI": ["sarvam", "sarvamai"],
    "Yellow.ai": ["yellowai", "yellow-ai"],
    "Observe.AI": ["observeai", "observe-ai"],
    "Ather Energy": ["atherenergy", "ather"],
    "Fractal Analytics": ["fractal", "fractalanalytics"],
    "LatentView Analytics": ["latentview", "latentviewanalytics"],
    "PhysicsWallah": ["physicswallah", "pw"],
    "Urban Company": ["urbancompany", "urbanclap"],
    "Pine Labs": ["pinelabs", "pine-labs"],
    "Fi Money": ["fimoney", "fi", "epifi"],
    "Kore.ai": ["koreai", "kore"],
    "Hevo Data": ["hevodata", "hevo"],
    "Smartly.io": ["smartlyio", "smartly"],
    "RELEX Solutions": ["relexsolutions", "relex"],
    "Checkout.com": ["checkoutcom", "checkout"],
    "Booking.com": ["booking", "bookingcom"],
    "Mistral AI": ["mistral", "mistralai"],
    "Hugging Face": ["huggingface"],
    "Sana Labs": ["sanalabs", "sana"],
    "Too Good To Go": ["toogoodtogo"],
    "Epidemic Sound": ["epidemicsound"],
    "Recorded Future": ["recordedfuture"],
    "Dune Analytics": ["dune", "duneanalytics"],
    "Skild AI": ["skildai", "skild-ai"],
    "Aurora Innovation": ["aurora", "aurorainnovation"],
    "UnitedHealth Group": ["unitedhealthgroup", "unitedhealth"],
    "Michelin North America": ["michelin", "michelinnorthamerica"],
    "Ameriprise Financial": ["ameriprise", "ameriprisefinancial"],
    "Boeing South Carolina": ["boeing", "boeingsouthcarolina"],
}

# Known Workday tenants: (tenant, datacenter, site). Checked first, no guessing.
WORKDAY_HINTS = {
    "NVIDIA": ("nvidia", "wd5", "NVIDIAExternalCareerSite"),
}

# Companies whose careers sites have their own API. Each probe returns a job count or None.
SKIPPED_PROBES = {
    "Meta": "careers site needs GraphQL doc IDs and session tokens; not probed",
}


def candidate_slugs(name: str) -> list[str]:
    if name in OVERRIDES:
        return OVERRIDES[name]
    lowered = name.lower()
    compact = re.sub(r"[^a-z0-9]", "", lowered)
    hyphenated = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    return list(dict.fromkeys([compact, hyphenated]))


def _get_json(url: str, method: str = "GET", body: dict | None = None):
    try:
        if method == "POST":
            resp = httpx.post(url, json=body, timeout=TIMEOUT, follow_redirects=True)
        else:
            resp = httpx.get(url, timeout=TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            return None
        return resp.json()
    except (httpx.HTTPError, ValueError):
        return None


def _count(data, key: str | None = None):
    """Number of items in a list (key=None) or in data[key]. None if the shape is wrong."""
    if key is None:
        return len(data) if isinstance(data, list) else None
    if isinstance(data, dict) and isinstance(data.get(key), list):
        return len(data[key])
    return None


def _personio_count(url: str):
    try:
        resp = httpx.get(url, timeout=TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            return None
        root = ElementTree.fromstring(resp.content)
        return len(root.findall("position")) or None
    except (httpx.HTTPError, ElementTree.ParseError):
        return None


# ---- Generic ATS probes: each takes a slug, returns a job count or None ----

def probe_greenhouse(slug):
    return _count(_get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"), "jobs")


def probe_lever(slug):
    return _count(_get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json"))


def probe_ashby(slug):
    return _count(_get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}"), "jobs")


def probe_smartrecruiters(slug):
    return _count(_get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"), "content")


def probe_workable(slug):
    c = _count(_get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}"), "jobs")
    if c:
        return c
    return _count(
        _get_json(
            f"https://apply.workable.com/api/v3/accounts/{slug}/jobs",
            method="POST",
            body={"query": "", "location": [], "department": [], "worktype": []},
        ),
        "results",
    )


def probe_recruitee(slug):
    return _count(_get_json(f"https://{slug}.recruitee.com/api/offers/"), "offers")


def probe_bamboohr(slug):
    return _count(_get_json(f"https://{slug}.bamboohr.com/careers/list"), "result")


def probe_personio(slug):
    return _personio_count(f"https://{slug}.jobs.personio.de/xml") or _personio_count(
        f"https://{slug}.jobs.personio.com/xml"
    )


def probe_teamtailor(slug):
    try:
        resp = httpx.get(f"https://{slug}.teamtailor.com/jobs.rss", timeout=TIMEOUT, follow_redirects=True)
        if resp.status_code != 200:
            return None
        root = ElementTree.fromstring(resp.content)
        return len(root.findall(".//item")) or None
    except (httpx.HTTPError, ElementTree.ParseError):
        return None


def probe_pinpoint(slug):
    return _count(_get_json(f"https://{slug}.pinpointhq.com/postings.json"), "data")


def probe_rippling(slug):
    data = _get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs")
    return _count(data) if isinstance(data, list) else _count(data, "jobs")


def probe_dover(slug):
    return _count(_get_json(f"https://app.dover.com/api/v1/careers-page/{slug}/jobs"), "results")


PROBES = [
    ("greenhouse", probe_greenhouse),
    ("lever", probe_lever),
    ("ashby", probe_ashby),
    ("smartrecruiters", probe_smartrecruiters),
    ("workable", probe_workable),
    ("teamtailor", probe_teamtailor),
    ("pinpoint", probe_pinpoint),
    ("rippling", probe_rippling),
    ("dover", probe_dover),
    ("recruitee", probe_recruitee),
    ("bamboohr", probe_bamboohr),
    ("personio", probe_personio),
]

# ---- Workday: tenant + datacenter + site, all guessed unless hinted ----

WORKDAY_DATACENTERS = ["wd1", "wd3", "wd5", "wd12"]


def probe_workday(slug: str, hint: tuple | None = None):
    """Returns ((tenant, datacenter, site), count) or (None, None)."""
    if hint:
        combos = [hint]
    else:
        sites = ["External", "Careers", f"{slug.capitalize()}Careers",
                 f"{slug.capitalize()}ExternalCareerSite"]
        combos = [(slug, wd, site) for wd in WORKDAY_DATACENTERS for site in sites]

    body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
    for tenant, wd, site in combos:
        url = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
        data = _get_json(url, method="POST", body=body)
        time.sleep(DELAY_SECONDS)
        count = _count(data, "jobPostings")
        if count:
            return (tenant, wd, site), count
    return None, None


# ---- Custom probes for big companies with their own careers APIs (unverified) ----

def probe_amazon():
    data = _get_json("https://www.amazon.jobs/en/search.json?result_limit=1")
    hits = data.get("hits") if isinstance(data, dict) else None
    return hits or None


def probe_microsoft():
    data = _get_json(
        "https://gcsservices.careers.microsoft.com/search/api/v1/search"
        "?q=&l=en_us&pg=1&pgSz=1"
    )
    try:
        return data["operationResult"]["result"]["totalJobs"] or None
    except (TypeError, KeyError):
        return None


def probe_google():
    data = _get_json("https://careers.google.com/api/v3/search/?page_size=1")
    count = data.get("count") if isinstance(data, dict) else None
    return count or None


def probe_apple():
    data = _get_json(
        "https://jobs.apple.com/api/v1/search",
        method="POST",
        body={"query": "", "filters": {}, "page": 1, "locale": "en-us", "sort": "relevance"},
    )
    total = data.get("totalRecords") if isinstance(data, dict) else None
    return total or None


CUSTOM_PROBES = {
    "Amazon": ("amazon", probe_amazon),
    "Microsoft": ("microsoft", probe_microsoft),
    "Google": ("google", probe_google),
    "Apple": ("apple", probe_apple),
}


def _entry(name: str, ats: str, token: str, count: int) -> dict:
    return {"name": name, "ats": ats, "token": token, "jobs": count}


def find_board(name: str):
    if name in SKIPPED_PROBES:
        return None

    # 1. Known Workday tenant
    if name in WORKDAY_HINTS:
        found, count = probe_workday(None, hint=WORKDAY_HINTS[name])
        if found:
            return _entry(name, "workday", "/".join(found), count)

    # 2. Custom big-company probes
    if name in CUSTOM_PROBES:
        ats, probe = CUSTOM_PROBES[name]
        count = probe()
        time.sleep(DELAY_SECONDS)
        if count:
            return _entry(name, ats, ats, count)
        return None

    # 3. Generic ATS probes across slug guesses
    slugs = candidate_slugs(name)
    for slug in slugs:
        for ats, probe in PROBES:
            count = probe(slug)
            time.sleep(DELAY_SECONDS)
            if count:
                return _entry(name, ats, slug, count)

    # 4. Workday last, since it's the slowest to try
    found, count = probe_workday(slugs[0])
    if found:
        return _entry(name, "workday", "/".join(found), count)

    return None


def write_config(entries: list[dict]) -> None:
    if CONFIG_PATH.exists():
        shutil.copy(CONFIG_PATH, CONFIG_PATH.with_name("config.py.bak"))

    lines = [
        "# Auto-generated by discover.py. Manual entries are kept on re-runs.",
        "# Each entry: name (shown in output), ats (fetcher key), token (board slug).",
        "# Workday tokens are tenant/datacenter/site.",
        "",
        "COMPANIES = [",
    ]
    for e in entries:
        lines.append(
            f'    {{"name": {json.dumps(e["name"])}, '
            f'"ats": {json.dumps(e["ats"])}, '
            f'"token": {json.dumps(e["token"])}}},'
        )
    lines.append("]")

    tmp = CONFIG_PATH.with_name("config.py.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)


def main() -> None:
    refresh = "--refresh" in sys.argv

    from notice_board import config  # current state of config.py

    # Keep existing entries; drop placeholders from the starter file.
    results = {
        c["name"]: c for c in config.COMPANIES
        if not c["token"].startswith("replace-")
    }
    existing_names = set(results)

    found, missed = [], []
    to_probe = []
    for name in SEED:
        if name in existing_names and not refresh:
            continue
        if name in SKIPPED_PROBES:
            print(f"Skipping {name}: {SKIPPED_PROBES[name]}")
            missed.append(name)
            continue
        if name not in to_probe:
            to_probe.append(name)

    print(f"Probing {len(to_probe)} companies...")
    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = {pool.submit(find_board, name): name for name in to_probe}
        for fut in as_completed(futs):
            name = futs[fut]
            try:
                entry = fut.result()
            except Exception as exc:
                print(f"Error probing {name}: {exc}")
                missed.append(name)
                continue
            if entry:
                print(f"Found {name}: {entry['ats']}/{entry['token']} ({entry['jobs']} jobs)", flush=True)
                results[name] = {k: entry[k] for k in ("name", "ats", "token")}
                found.append(f"{name} -> {entry['ats']}/{entry['token']} ({entry['jobs']} jobs)")
            else:
                missed.append(name)

    if found:
        write_config(list(results.values()))
        print(f"\nWrote {len(results)} entries to {CONFIG_PATH.name} "
              f"(backup: config.py.bak)")
    else:
        print(f"\nNothing new found; {CONFIG_PATH.name} unchanged.")

    print(f"\nFound this run ({len(found)}):")
    for line in found:
        print(f"  {line}")
    print(f"\nNot found or skipped ({len(missed)}):")
    print("  " + ", ".join(missed) if missed else "  none")
    print("\nCheck job counts. A board with an unexpected count may belong "
          "to a different company that shares the name.")


if __name__ == "__main__":
    main()