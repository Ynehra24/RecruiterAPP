"""
Decides which postings you care about. Edit these lists to change what passes.

A title passes if it matches INCLUDE and does not match EXCLUDE.
A location passes if its country code is IN or US, or it mentions a known city or country.

Phase 1 complete
"""
import re

INCLUDE_TITLE = re.compile(
    r"\b(engineer\w*|scientist|machine learning|ml|ai|nlp|llm|data|software|"
    r"research\w*|developer|intern|student|applied)\b",
    re.IGNORECASE,
)

EXCLUDE_TITLE = re.compile(
    r"\b(technician|recruiter|counsel|sales|manager|director|head|vp|lead|"
    r"designer|associate|specialist|coordinator|mechanic|analyst|advisor)\b",
    re.IGNORECASE,
)

# Amazon-style locations start with a country code, e.g. "IN, KA, Bengaluru".
COUNTRY_CODES = {"IN", "US"}

LOCATION_KEYWORDS = re.compile(
    r"india|united states|bengaluru|bangalore|hyderabad|pune|mumbai|chennai|"
    r"gurugram|gurgaon|noida|delhi|kolkata|"
    r"san francisco|seattle|new york|boston|austin|pittsburgh|minneapolis|"
    r"saint paul|st\. paul|bloomington|charleston|greenville|"
    r"santa clara|mountain view|sunnyvale|redmond|bellevue|palo alto|"
    r"cupertino|menlo park|chicago|los angeles|san jose",
    re.IGNORECASE,
)


def location_ok(location: str | None) -> bool:
    if not location:
        return False
    first_part = location.split(",")[0].strip().upper()
    if first_part in COUNTRY_CODES:
        return True
    return bool(LOCATION_KEYWORDS.search(location))


def matches(title: str, location: str | None) -> bool:
    title = title or ""
    if not INCLUDE_TITLE.search(title):
        return False
    if EXCLUDE_TITLE.search(title):
        return False
    return location_ok(location)