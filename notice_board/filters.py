"""
Decides which postings you care about. Edit these lists to change what passes.

Stage A (deterministic):
- Title must match INCLUDE_TITLE and not match EXCLUDE_TITLE.
- Title must not contain senior/staff/principal/distinguished/lead/iii/iv.
- Description must not require 2 or more years of experience.
- Location must pass location_ok.
"""
import html
import re

from notice_board.settings import INCLUDE_EUROPE_ROLES, INCLUDE_US_ROLES

INCLUDE_TITLE = re.compile(
    r"\b(machine learning|ml engineer|ml scientist|ml|applied scientist|research scientist|"
    r"research engineer|nlp|llm|deep learning|computer vision|data scientist|data engineer|"
    r"software engineer|software engineering|software development engineer|software dev engineer|"
    r"sde|software developer|ai engineer|ai scientist|ai architect|solutions architect|"
    r"solutions engineer|forward deployed engineer|developer advocate|developer relations|"
    r"customer engineer|(software|ml|ai|data|research|applied) intern)\b",
    re.IGNORECASE,
)

EXCLUDE_TITLE = re.compile(
    r"\b(hardware|mechanical|electrical|avionics|controls?|commissioning|safety|construction|"
    r"technician|network|manufacturing|quality|test|sdet|satellite|installation|data center|"
    r"operations|sales|recruiter|counsel|manager|director|head|vp|lead|designer|associate|"
    r"specialist|coordinator|analyst|advisor|product|program|account|fauna|leo|prime air|"
    r"asic|soc|silicon|firmware|embedded|layout|packaging|integrity|validation|fpga|pcb|"
    r"business developer|assistant|animator|salesforce|sap|hr|human resources|strategist|"
    r"mba|bus)\b",
    re.IGNORECASE,
)

SENIOR_TITLE = re.compile(
    r"\b(senior|sr|staff|principal|distinguished|lead|ii|iii|iv)\b",
    re.IGNORECASE,
)

CLEARANCE_RE = re.compile(
    r"\b(?:clearance|ts/sci|top\s+secret|public\s+trust|"
    r"u\.?s\.?\s+citizen(?:ship)?|american\s+citizen(?:ship)?|citizenship\s+required|"
    r"permanent\s+resident|green\s+card|itar|"
    r"no\s+(?:visa\s+)?sponsorship|will\s+not\s+sponsor|unable\s+to\s+sponsor|"
    r"does\s+not\s+sponsor|without\s+sponsorship)\b",
    re.IGNORECASE,
)

YEARS_RE = re.compile(
    r"\b(\d+)\s*\+?\s*(?:years?|yrs?)\b"
    r"|\b(?:minimum\s+of|at\s+least)\s+(\d+)\s*(?:\+?\s*(?:years?|yrs?)|(?=\s*(?:$|[,.;:!?)]|\bof\s+experience\b|\bexperience\b)))",
    re.IGNORECASE,
)

TENURE_SUFFIX_RE = re.compile(
    r"^\s*(?:in\s+business|of\s+(?:history|heritage|excellence|innovation|serving|helping|delivering|success|growth)|ago\b|old\b)",
    re.IGNORECASE,
)
TENURE_CONTEXT_RE = re.compile(
    r"\b(?:in\s+business|of\s+history|serving\s+(?:customers|clients)|we\s+have\s+been|our\s+company|founded|established|celebrating)\b",
    re.IGNORECASE,
)
EXPERIENCE_CONTEXT_RE = re.compile(
    r"\b(?:experience|exp|background|proficiency|working\s+with|hands[- ]on)\b",
    re.IGNORECASE,
)

IN_COUNTRY_CODES = {"IN"}
US_COUNTRY_CODES = {"US"}
EUROPE_COUNTRY_CODES = {
    # Scandinavia / Nordics (primary)
    "SE", "DK", "NO", "FI", "IS",
    # Broader Europe
    "DE", "NL", "GB", "UK", "IE", "FR", "CH", "PL", "ES", "EE",
    "AT", "BE", "PT", "IT", "CZ", "LU", "EU", "EMEA",
}

IN_LOCATION_KEYWORDS = re.compile(
    r"\b(?:india|bengaluru|bangalore|hyderabad|pune|mumbai|chennai|"
    r"gurugram|gurgaon|noida|delhi|kolkata|ahmedabad|kochi|jaipur|chandigarh|indore)\b",
    re.IGNORECASE,
)

US_LOCATION_KEYWORDS = re.compile(
    r"\b(?:united states|san francisco|seattle|new york|boston|austin|pittsburgh|minneapolis|"
    r"saint paul|st\. paul|bloomington|charleston|greenville|"
    r"santa clara|mountain view|sunnyvale|redmond|bellevue|palo alto|"
    r"cupertino|menlo park|chicago|los angeles|san jose)\b",
    re.IGNORECASE,
)

EUROPE_LOCATION_KEYWORDS = re.compile(
    r"\b(?:sweden|stockholm|gothenburg|göteborg|malmö|malmo|lund|uppsala|linköping|linkoping|"
    r"denmark|copenhagen|københavn|aarhus|odense|"
    r"norway|oslo|bergen|trondheim|stavanger|"
    r"finland|helsinki|espoo|tampere|oulu|turku|"
    r"iceland|reykjavik|reykjavík|"
    r"scandinavia|nordic|nordics|"
    r"europe|emea|european union|"
    r"germany|berlin|munich|münchen|hamburg|frankfurt|stuttgart|karlsruhe|"
    r"netherlands|amsterdam|rotterdam|utrecht|eindhoven|delft|"
    r"united kingdom|london|cambridge|oxford|manchester|edinburgh|bristol|"
    r"ireland|dublin|cork|galway|"
    r"france|paris|lyon|grenoble|toulouse|"
    r"switzerland|zurich|zürich|geneva|basel|lausanne|"
    r"poland|warsaw|krakow|kraków|wroclaw|wrocław|gdansk|gdańsk|"
    r"spain|madrid|barcelona|estonia|tallinn|"
    r"austria|vienna|belgium|brussels|portugal|lisbon|porto|"
    r"czechia|czech republic|prague|italy|milan|rome|luxembourg)\b",
    re.IGNORECASE,
)


def location_ok(location: str | None) -> bool:
    if not location:
        return False
    first_part = location.split(",")[0].strip().upper()
    if first_part in IN_COUNTRY_CODES or IN_LOCATION_KEYWORDS.search(location):
        return True
    if INCLUDE_EUROPE_ROLES:
        if first_part in EUROPE_COUNTRY_CODES or EUROPE_LOCATION_KEYWORDS.search(location):
            return True
    if INCLUDE_US_ROLES:
        if first_part in US_COUNTRY_CODES or US_LOCATION_KEYWORDS.search(location):
            return True
    return False


def _is_company_tenure(text: str, start: int, end: int) -> bool:
    after = text[end : end + 50]
    if TENURE_SUFFIX_RE.match(after):
        return True
    window = text[max(0, start - 50) : min(len(text), end + 50)]
    if TENURE_CONTEXT_RE.search(window) and not EXPERIENCE_CONTEXT_RE.search(window):
        return True
    return False


def requires_two_plus_years(description: str | None) -> bool:
    """Return True if the description appears to require 2 or more years of experience."""
    if not description:
        return False
    plain = re.sub(r"<[^>]+>", " ", html.unescape(description))
    plain = re.sub(r"\s+", " ", plain)
    for m in YEARS_RE.finditer(plain):
        num_str = m.group(1) or m.group(2)
        if not num_str:
            continue
        if int(num_str) >= 2 and not _is_company_tenure(plain, m.start(), m.end()):
            return True
    return False


def requires_clearance(title: str, description: str | None) -> bool:
    """Return True if title or description mentions security clearance requirements."""
    if CLEARANCE_RE.search(title or ""):
        return True
    if not description:
        return False
    plain = re.sub(r"<[^>]+>", " ", html.unescape(description))
    return bool(CLEARANCE_RE.search(plain))


def stage_a_reason(title: str, location: str | None, description: str | None = None) -> str | None:
    """Return None if the posting passes Stage A, or a failure reason string."""
    title = title or ""
    if not INCLUDE_TITLE.search(title):
        return "title_not_included"
    if EXCLUDE_TITLE.search(title):
        return "title_excluded"
    if SENIOR_TITLE.search(title):
        return "senior_title"
    if not location_ok(location):
        return "location_excluded"
    if requires_clearance(title, description):
        return "clearance_required"
    if requires_two_plus_years(description):
        return "requires_2plus_years"
    return None


def matches(title: str, location: str | None, description: str | None = None) -> bool:
    return stage_a_reason(title, location, description) is None