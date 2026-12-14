"""
Local skill-graph ("nexus") pre-scorer.

Builds a weighted skill/domain graph, anchors the nexus (distance 0) on skills
found in the candidate's resume, and computes shortest graph distances via Dijkstra.
Jobs that sit far from the nexus lose relatability points and are rejected in <1ms
before any LLM call is made.
"""
import heapq
import html
import re

# Canonical skill/domain nodes -> regex pattern
SKILL_PATTERNS: dict[str, re.Pattern] = {
    "python": re.compile(r"\bpython\b", re.I),
    "cpp": re.compile(r"\b(?:c\+\+|cpp)\b", re.I),
    "java": re.compile(r"\bjava\b", re.I),
    "typescript_js": re.compile(r"\b(?:typescript|javascript|node\.?js)\b", re.I),
    "sql": re.compile(r"\b(?:sql|postgres(?:ql)?|mysql|sqlite)\b", re.I),
    "ml": re.compile(r"\b(?:machine learning|ml)\b", re.I),
    "deep_learning": re.compile(r"\b(?:deep learning|neural networks?|transformers?)\b", re.I),
    "pytorch": re.compile(r"\bpytorch\b", re.I),
    "tensorflow": re.compile(r"\btensorflow\b", re.I),
    "llm": re.compile(r"\b(?:llms?|large language models?|generative ai|genai|gen ai|agentic)\b", re.I),
    "rag": re.compile(r"\b(?:rag|retrieval[- ]augmented|vector (?:db|database|search)|embeddings?)\b", re.I),
    "nlp": re.compile(r"\b(?:nlp|natural language processing)\b", re.I),
    "cv": re.compile(r"\b(?:computer vision|multimodal|image processing|opencv)\b", re.I),
    "data_science": re.compile(r"\b(?:data scien(?:ce|tist)|statistics|statistical modeling|pandas|numpy|scikit-learn)\b", re.I),
    "data_eng": re.compile(r"\b(?:data engineer(?:ing)?|etl|spark|kafka|airflow|data pipeline)\b", re.I),
    "backend": re.compile(r"\b(?:backend|back-end|api|rest|fastapi|flask|django|microservices?|distributed systems?)\b", re.I),
    "swe": re.compile(r"\b(?:software engineer(?:ing)?|software development|sde|algorithms?|data structures?)\b", re.I),
    "cloud": re.compile(r"\b(?:aws|gcp|azure|docker|kubernetes|k8s|ci/cd)\b", re.I),
    "frontend": re.compile(r"\b(?:react|angular|vue|frontend|front-end|css|html)\b", re.I),
    "mobile": re.compile(r"\b(?:ios|swift|android|kotlin|flutter|react native)\b", re.I),
    "erp": re.compile(r"\b(?:salesforce|sap|workday|servicenow|oracle erp|peoplesoft)\b", re.I),
    "embedded": re.compile(r"\b(?:firmware|embedded|rtos|fpga|verilog|vhdl|asic)\b", re.I),
}

# Undirected weighted edges (smaller = closer / higher relatability)
EDGES: list[tuple[str, str, float]] = [
    ("llm", "rag", 1.0),
    ("llm", "nlp", 1.0),
    ("llm", "deep_learning", 1.0),
    ("deep_learning", "pytorch", 1.0),
    ("deep_learning", "tensorflow", 1.0),
    ("deep_learning", "ml", 1.0),
    ("deep_learning", "cv", 1.2),
    ("ml", "pytorch", 1.0),
    ("ml", "tensorflow", 1.2),
    ("ml", "data_science", 1.0),
    ("ml", "python", 1.0),
    ("ml", "swe", 1.5),
    ("data_science", "sql", 1.0),
    ("data_science", "python", 1.0),
    ("data_science", "data_eng", 1.4),
    ("data_eng", "sql", 1.0),
    ("data_eng", "python", 1.2),
    ("data_eng", "cloud", 1.5),
    ("python", "backend", 1.0),
    ("python", "swe", 1.0),
    ("cpp", "swe", 1.2),
    ("java", "backend", 1.2),
    ("java", "swe", 1.2),
    ("backend", "sql", 1.0),
    ("backend", "swe", 1.0),
    ("backend", "cloud", 1.3),
    ("swe", "cloud", 1.6),
    ("swe", "typescript_js", 1.8),
    ("typescript_js", "frontend", 1.2),
    ("typescript_js", "backend", 1.5),
    ("cpp", "embedded", 2.5),
    ("java", "mobile", 2.5),
]


def _build_adj() -> dict[str, list[tuple[str, float]]]:
    adj: dict[str, list[tuple[str, float]]] = {k: [] for k in SKILL_PATTERNS}
    for a, b, w in EDGES:
        adj[a].append((b, w))
        adj[b].append((a, w))
    return adj


_ADJ = _build_adj()


def extract_skills(text: str | None) -> set[str]:
    if not text:
        return set()
    plain = re.sub(r"<[^>]+>", " ", html.unescape(text))
    return {name for name, pat in SKILL_PATTERNS.items() if pat.search(plain)}


def compute_nexus_distances(resume_text: str) -> dict[str, float]:
    """Return shortest graph distance from the resume's skill nexus to each reachable skill."""
    seeds = extract_skills(resume_text)
    if not seeds:
        return {}
    dist: dict[str, float] = {s: 0.0 for s in seeds}
    pq: list[tuple[float, str]] = [(0.0, s) for s in seeds]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, float("inf")):
            continue
        for v, w in _ADJ.get(u, ()):
            nd = d + w
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return dist


def score_job(job: dict, nexus_dist: dict[str, float]) -> tuple[int, str]:
    """Score a job 0-100 based on graph distance from the resume nexus.

    Returns (score, short_reason).
    """
    if not nexus_dist:
        return 50, "no resume skills extracted"

    title_skills = extract_skills(job.get("title"))
    desc_skills = extract_skills(job.get("description"))
    all_skills = title_skills | desc_skills

    if not all_skills:
        # No concrete stack keywords in short description; neutral pass-through if title is entry-level SWE/ML.
        return 50, "no specific stack keywords listed"

    total_weight = 0.0
    relatability_sum = 0.0
    matched_core = []
    distant_or_missing = []

    for skill in sorted(all_skills):
        weight = 2.0 if skill in title_skills else 1.0
        total_weight += weight
        d = nexus_dist.get(skill)
        if d is None:
            pts = 0.0
            distant_or_missing.append(skill)
        else:
            # Lose 30% relatability per hop away from nexus; 0 at >=3.33 hops.
            pts = max(0.0, 1.0 - 0.30 * d)
            if d == 0.0:
                matched_core.append(skill)
            elif pts < 0.5:
                distant_or_missing.append(skill)
        relatability_sum += weight * pts

    avg_relatability = relatability_sum / total_weight if total_weight else 0.0
    core_bonus = min(15.0, len(matched_core) * 3.0)
    score = int(round(min(100.0, avg_relatability * 85.0 + core_bonus)))

    if matched_core:
        reason = f"nexus={','.join(matched_core[:4])}"
    elif distant_or_missing:
        reason = f"far_from_nexus={','.join(distant_or_missing[:4])}"
    else:
        reason = "partial_graph_overlap"
    return score, reason
