"""Heuristic: does a JSON payload contain a list of job postings?"""

from __future__ import annotations

from typing import Any

TITLE_KEYS = {
    "title", "jobtitle", "job_title", "postingtitle", "posting_title", "requisitiontitle",
    "designation", "position", "positionname", "position_name", "jobname", "job_name", "role",
    "externaltitle", "title_en", "name", "text", "reqtitle",
}  # fmt: skip
# A job item needs a title-like key AND at least one of these job-specific keys.
# Generic keys (id, url, slug, date, categories, created/published timestamps) don't count:
# blog posts, news and CMS blocks have those too.
STRONG_JOB_KEYS = {
    "location", "locations", "joblocation", "job_location", "city", "locationstext",
    "primarylocation", "locationname", "location_name", "worklocation", "work_location",
    "department", "departments", "departmentname", "team", "jobid", "job_id", "reqid", "req_id",
    "requisitionid", "requisition_id", "requisitionnumber", "jobreqid", "jobnumber", "job_number",
    "applyurl", "apply_url", "applyformurl", "apply_job_url", "applicationurl", "absolute_url",
    "hostedurl", "externalpath", "postedon", "posted_on", "posteddate", "posted_date",
    "postingdate", "experience", "experience_range", "minexp", "maxexp", "min_experience",
    "max_experience", "employmenttype", "employment_type", "jobtype", "job_type", "worktype",
    "workplacetype", "contract_type", "shortcode", "jobcode", "job_code", "application_deadline",
    "expmin", "expmax", "jobdescription", "job_description", "jobdescriptionurl",
}  # fmt: skip
NON_JOB_URL = __import__("re").compile(
    r"master|config|filter|facet|lookup|dropdown|blog|news|press|media|article|posts|cms|"
    r"testimonial|widget|salesiq|parastorage|translation|menu|navigation|_next/data|page-data",
    __import__("re").I,
)


def _norm(k: str) -> str:
    return k.replace("-", "_").lower()


JOB_URL_PATH = __import__("re").compile(
    r"\bjobs?\b|jobs?(?=[A-Z_-])|jobpost|openings?|vacanc|positions?|requisitions?|postings?|reqlist",
    __import__("re").I,
)


def _looks_like_job(d: dict, url_says_jobs: bool = False) -> bool:
    keys = {_norm(k) for k in d}
    title = keys & TITLE_KEYS
    if not title:
        return False
    strong = keys & STRONG_JOB_KEYS
    # An endpoint literally named jobs/openings/... only needs a specific title key, or a
    # generic one ("name"/"text") plus one job-specific key.
    if url_says_jobs:
        return not title <= {"name", "text"} or bool(strong)
    # "name"/"text" are generic (people, products): need two job-specific keys, e.g. not just
    # name+location (employee stories).
    return len(strong) >= (2 if title <= {"name", "text"} else 1)


def find_job_list(
    data: Any, depth: int = 0, path: str = "$", url: str | None = None
) -> tuple[str, list[dict]] | None:
    """Return (json_path, items) for the list that best looks like job postings.

    A list whose items carry job-specific keys (location, department, apply URL...) always beats
    one accepted only because the endpoint is named jobs/careers (`url` relaxes the item test,
    but then facet lists like countries could win on length alone)."""
    from urllib.parse import urlsplit

    url_says_jobs = bool(url and JOB_URL_PATH.search(urlsplit(url).path))
    found = _scan(data, 0, path, url_says_jobs)
    if not found:
        return None
    _, p, items = found
    return p, items


def _scan(data: Any, depth: int, path: str, relaxed_ok: bool) -> tuple[int, str, list] | None:
    if depth > 7:
        return None
    best: tuple[int, str, list] | None = None
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data[:20]):
        sample = data[:20]
        need = max(1, len(sample) // 2)
        if sum(_looks_like_job(x) for x in sample) >= need:
            best = (2, path, data)
        elif relaxed_ok and sum(_looks_like_job(x, True) for x in sample) >= need:
            best = (1, path, data)
    children: list[tuple[str, Any]] = []
    if isinstance(data, dict):
        children = [(f"{path}.{k}", v) for k, v in data.items()]
    elif isinstance(data, list):
        children = [(f"{path}[0]", data[0])] if data else []
    for p, child in children:
        if isinstance(child, dict | list):
            f = _scan(child, depth + 1, p, relaxed_ok)
            if f and (best is None or (f[0], len(f[2])) > (best[0], len(best[2]))):
                best = f
    return best


def total_hint(data: Any) -> int | None:
    """A 'total' count in the payload, if the API reports one."""
    if isinstance(data, dict):
        for k in ("total", "totalCount", "total_count", "totalFound", "totalResults", "count",
                  "totalHits", "totalJobs", "hits"):  # fmt: skip
            v = data.get(k)
            if isinstance(v, int) and not isinstance(v, bool):
                return v
        for k in ("data", "meta", "result", "results", "pagination", "paging", "searchResults"):
            if isinstance(data.get(k), dict):
                t = total_hint(data[k])
                if t is not None:
                    return t
    return None
