"""Detect job platforms from evidence URLs (links, iframes, scripts, network calls).

Pure functions, no I/O, so they're unit-testable. A token is only reported when it is
literally present in an observed URL; nothing is inferred from company names.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

# Evidence strength by where the URL was seen.
SOURCE_WEIGHT = {
    "network": 5,  # the page actually called it
    "navigated": 5,  # we loaded it as a page
    "iframe": 4,
    "csv_api_tested": 4,
    "link": 3,
    "form": 2,
    "html": 2,  # URL found in page HTML (inline scripts, data attributes)
    "script": 1,
}

ADAPTER_TAG = {
    "Greenhouse": "greenhouse",
    "Lever": "lever",
    "Ashby": "ashby",
    "Workable": "workable",
    "SmartRecruiters": "smartrecruiters",
    "Workday": "workday",
    "Darwinbox": "darwinbox",
    "Keka": "keka",
    "Kula": "kula",
    "Zoho Recruit": "zoho_recruit",
    "SAP SuccessFactors": "successfactors",
    "Oracle HCM": "oracle_hcm",
    "Phenom": "phenom",
    "Eightfold": "eightfold",
    "Freshteam": "freshteam",
    "TurboHire": "turbohire",
    "RippleHire": "ripplehire",
    "iCIMS": "icims",
    "JazzHR": "jazzhr",
    "Recruitee": "recruitee",
    "Breezy HR": "breezy",
    "Teamtailor": "teamtailor",
    "Personio": "personio",
    "BambooHR": "bamboohr",
    "Trakstar Hire": "trakstar",
    "Taleo": "taleo",
    "Jobvite": "jobvite",
    "Avature": "avature",
    "Gem": "gem",
    "CareerPuck": "careerpuck",
    "PyjamaHR": "pyjamahr",
    "Recruiterflow": "recruiterflow",
    "Ceipal": "ceipal",
    "HROne": "hrone",
    "Klimb": "klimb",
    "Custom (JSON API)": "custom_json",
    "Custom (HTML)": "generic_browser",
}

# Platforms whose jobs API is only discoverable by watching the page's own network calls.
NEEDS_NETWORK_CAPTURE = {
    "Darwinbox",
    "Keka",
    "Kula",
    "Zoho Recruit",
    "SAP SuccessFactors",
    "Oracle HCM",
    "Phenom",
    "Eightfold",
    "Freshteam",
    "TurboHire",
    "RippleHire",
    "iCIMS",
    "Taleo",
    "Avature",
    "PyjamaHR",
    "HROne",
    "Klimb",
    "Ceipal",
}

_RESERVED_SEGMENTS = {
    "", "embed", "v1", "v0", "api", "j", "jobs", "job", "careers", "en-us", "en", "wday",
    "static", "assets", "favicon.ico", "robots.txt", "sitemap.xml", "oneclick-ui", "js",
}  # fmt: skip

_SUBDOMAIN_STOP = {
    "www",
    "help",
    "blog",
    "support",
    "docs",
    "status",
    "app",
    "api",
    "cdn",
    "static",
}


@dataclass(frozen=True)
class Rule:
    platform: str
    pattern: re.Pattern
    token: callable  # (match, url) -> str | None


def _g(i: int):
    return lambda m, url: m.group(i)


def _rx(p: str) -> re.Pattern:
    return re.compile(p, re.I)


def _workday_token(m: re.Match, url: str) -> str | None:
    host = f"{m.group('tenant')}.{m.group('wd')}.myworkdayjobs.com"
    if m.group("cxs_tenant"):
        return f"{host}|{m.group('cxs_tenant')}|{m.group('cxs_site')}"
    site = m.group("site")
    if not site or site.lower() in _RESERVED_SEGMENTS or re.fullmatch(r"[a-z]{2}-[A-Z]{2}", site):
        return None
    return f"{host}|{m.group('tenant')}|{site}"


def _query_token(param: str, prefix_host: bool = True):
    def f(m: re.Match, url: str) -> str | None:
        q = parse_qs(urlsplit(url).query)
        v = (q.get(param) or [None])[0]
        if not v:
            return None
        return f"{urlsplit(url).netloc.lower()}|{v}" if prefix_host else v

    return f


SKIP = "__skip__"  # token function says: this URL is the vendor's own site, not a customer board


def _host(m: re.Match, url: str) -> str | None:
    host = urlsplit(url).netloc.lower()
    return SKIP if host.split(".")[0] in _SUBDOMAIN_STOP else host


def _sf_token(m: re.Match, url: str) -> str | None:
    q = parse_qs(urlsplit(url).query)
    company = (q.get("company") or [None])[0]
    return f"{urlsplit(url).netloc.lower()}|{company}" if company else None


def _oracle_token(m: re.Match, url: str) -> str | None:
    host = urlsplit(url).netloc.lower()
    site = m.groupdict().get("site")
    if not site:
        found = re.search(r"siteNumber=([\w-]+)", url)
        site = found.group(1) if found else None
    return f"{host}|{site}" if site else None


RULES: list[Rule] = [
    # Greenhouse
    Rule(
        "Greenhouse",
        _rx(r"greenhouse\.io/embed/job_board(?:/js)?\?(?:[^#\s]*&)?for=([\w-]+)"),
        _g(1),
    ),
    Rule("Greenhouse", _rx(r"boards-api\.greenhouse\.io/v1/boards/([\w-]+)"), _g(1)),
    Rule("Greenhouse", _rx(r"//(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/([\w-]+)"), _g(1)),
    # Lever
    Rule("Lever", _rx(r"//jobs\.(?:eu\.)?lever\.co/([\w.-]+)"), _g(1)),
    Rule("Lever", _rx(r"//api\.(?:eu\.)?lever\.co/v0/postings/([\w.-]+)"), _g(1)),
    # Ashby
    Rule("Ashby", _rx(r"//api\.ashbyhq\.com/posting-api/job-board/([^/?#\s\"']+)"), _g(1)),
    Rule("Ashby", _rx(r"//jobs\.ashbyhq\.com/([^/?#\s\"']+)"), _g(1)),
    # Workable
    Rule("Workable", _rx(r"//apply\.workable\.com/api/v\d/(?:widget/)?accounts/([\w-]+)"), _g(1)),
    Rule("Workable", _rx(r"//apply\.workable\.com/([\w-]+)"), _g(1)),
    Rule("Workable", _rx(r"//(?!apply\.|www\.|resources\.|help\.)([\w-]+)\.workable\.com"), _g(1)),
    # SmartRecruiters
    Rule("SmartRecruiters", _rx(r"//api\.smartrecruiters\.com/v1/companies/([\w-]+)"), _g(1)),
    Rule("SmartRecruiters", _rx(r"//(?:jobs|careers)\.smartrecruiters\.com/([\w-]+)"), _g(1)),
    # Workday
    Rule(
        "Workday",
        _rx(
            r"//(?P<tenant>[\w-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com"
            r"(?:/wday/cxs/(?P<cxs_tenant>[\w-]+)/(?P<cxs_site>[\w-]+)"
            r"|(?:/[a-z]{2}-[A-Z]{2})?/(?P<site>[\w-]+))?"
        ),
        _workday_token,
    ),
    Rule(
        "Workday",
        _rx(r"//(wd\d+)\.myworkdaysite\.com/(?:[a-z]{2}-[A-Z]{2}/)?recruiting/([\w-]+)/([\w-]+)"),
        lambda m, url: f"{m.group(1)}.myworkdaysite.com|{m.group(2)}|{m.group(3)}",
    ),
    # Indian HR suites
    Rule("Darwinbox", _rx(r"//[\w.-]+\.darwinbox\.(?:in|com)\b"), _host),
    Rule("Keka", _rx(r"//(?!cdn\.)([\w-]+)\.keka\.com/careers"), _g(1)),
    Rule("Kula", _rx(r"//careers\.kula\.ai/([\w-]+)"), _g(1)),
    Rule("Zoho Recruit", _rx(r"//[\w.-]+\.zohorecruit\.(?:com|in|eu)\b"), _host),
    # Enterprise suites
    Rule(
        "SAP SuccessFactors",
        _rx(r"//[\w.-]+\.successfactors\.(?:com|eu)/(?:career|sfcareer)"),
        _sf_token,
    ),
    Rule("SAP SuccessFactors", _rx(r"//rmkcdn\.successfactors\.com/"), lambda m, url: None),
    Rule(
        "Oracle HCM",
        _rx(r"//[\w.-]+\.oraclecloud\.com/hcmUI/CandidateExperience/[\w-]+/sites/(?P<site>[\w-]+)"),
        _oracle_token,
    ),
    Rule(
        "Oracle HCM",
        _rx(r"//[\w.-]+\.oraclecloud\.com/hcmRestApi/resources/[\w.]+/recruitingCE"),
        _oracle_token,
    ),
    Rule("Phenom", _rx(r"//(?:cdn|assets|content)[\w-]*\.phenompeople\.com/"), lambda m, url: None),
    Rule("Phenom", _rx(r"//[\w.-]+\.phenompeople\.com/"), lambda m, url: None),
    Rule("Eightfold", _rx(r"//([\w-]+)\.eightfold\.ai/(?:careers|api/apply)"), _g(1)),
    # Eightfold hosted on the company's own domain (PCSX search API / apply API)
    Rule(
        "Eightfold",
        _rx(r"//[\w.-]+/api/(?:pcsx/search|apply/v2/jobs)\?[^#\s]*domain="),
        _query_token("domain"),
    ),
    # Smaller ATSs
    Rule("Freshteam", _rx(r"//([\w-]+)\.freshteam\.com/jobs"), _g(1)),
    Rule("TurboHire", _rx(r"//[\w.-]+\.turbohire\.co\b"), _host),
    Rule("RippleHire", _rx(r"//[\w.-]+\.ripplehire\.com\b"), _query_token("token")),
    Rule("iCIMS", _rx(r"//[\w.-]+\.icims\.com\b"), _host),
    Rule("JazzHR", _rx(r"//([\w-]+)\.applytojob\.com"), _g(1)),
    Rule("Recruitee", _rx(r"//([\w-]+)\.recruitee\.com"), _g(1)),
    Rule("Breezy HR", _rx(r"//([\w-]+)\.breezy\.hr"), _g(1)),
    Rule("Teamtailor", _rx(r"//([\w-]+)\.teamtailor\.com"), _g(1)),
    Rule("Personio", _rx(r"//([\w-]+)\.jobs\.personio\.(?:de|com)"), _g(1)),
    Rule("BambooHR", _rx(r"//([\w-]+)\.bamboohr\.com/(?:careers|jobs)"), _g(1)),
    Rule("Trakstar Hire", _rx(r"//([\w-]+)\.(?:hire\.trakstar\.com|recruiterbox\.com)"), _g(1)),
    Rule("Taleo", _rx(r"//[\w.-]+\.taleo\.net\b"), _host),
    Rule("Jobvite", _rx(r"//jobs\.jobvite\.com/([\w-]+)"), _g(1)),
    Rule("Avature", _rx(r"//[\w.-]+\.avature\.net\b"), _host),
    Rule("Gem", _rx(r"//jobs\.gem\.com/([\w-]+)"), _g(1)),
    Rule("CareerPuck", _rx(r"//app\.careerpuck\.com/job-board/([\w-]+)"), _g(1)),
    Rule("PyjamaHR", _rx(r"//[\w.-]*pyjamahr\.com/"), lambda m, url: None),
    Rule("Recruiterflow", _rx(r"//recruiterflow\.com/([\w-]+)/jobs"), _g(1)),
    Rule("Ceipal", _rx(r"//[\w.-]*ceipal\.com/"), lambda m, url: None),
    Rule("HROne", _rx(r"//[\w.-]*hrone\.cloud/"), lambda m, url: None),
    Rule("Klimb", _rx(r"//[\w.-]*klimb\.io/"), lambda m, url: None),
]

# Job boards we must not scrape (ToS) plus other third-party boards. Seeing only these
# => EXTERNAL_BOARD_ONLY.
FORBIDDEN_BOARDS = {
    "LinkedIn": _rx(r"//(?:[\w-]+\.)?linkedin\.com/(?:jobs|company/[^/?#]+/jobs)"),
    "Naukri": _rx(r"//(?:[\w-]+\.)?naukri\.com/"),
    "Indeed": _rx(r"//(?:[\w-]+\.)?indeed\.(?:com|co\.in)/"),
    "Glassdoor": _rx(r"//(?:[\w-]+\.)?glassdoor\.(?:com|co\.in)/"),
}
OTHER_BOARDS = {
    "Wellfound": _rx(r"//(?:wellfound\.com|angel\.co)/"),
    "Instahyre": _rx(r"//(?:www\.)?instahyre\.com/"),
    "Cutshort": _rx(r"//(?:www\.)?cutshort\.io/"),
    "iimjobs/hirist": _rx(r"//(?:www\.)?(?:iimjobs|hirist)\.com/"),
    "Foundit": _rx(r"//(?:www\.)?foundit\.in/"),
}
FORBIDDEN_HOSTS = re.compile(
    r"(?:^|\.)(?:linkedin\.com|naukri\.com|indeed\.com|indeed\.co\.in|glassdoor\.com|glassdoor\.co\.in)$",
    re.I,
)


def is_forbidden_host(url: str) -> bool:
    return bool(FORBIDDEN_HOSTS.search(urlsplit(url).netloc))


@dataclass
class Signal:
    platform: str
    token: str | None
    url: str
    source: str


@dataclass
class PlatformCandidate:
    platform: str
    score: int = 0
    tokens: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    best_evidence: Signal | None = None

    @property
    def token(self) -> str | None:
        if not self.tokens:
            return None
        return max(self.tokens.items(), key=lambda kv: kv[1])[0]


def _valid_token(platform: str, token: str | None) -> str | None:
    if token is None:
        return None
    if platform in {"Workday", "Darwinbox", "Zoho Recruit", "TurboHire", "RippleHire", "iCIMS",
                    "Taleo", "Avature", "SAP SuccessFactors", "Oracle HCM"}:  # fmt: skip
        return token
    return None if token.lower() in _RESERVED_SEGMENTS else token


def detect_signals(url: str, source: str) -> list[Signal]:
    out: list[Signal] = []
    seen: set[str] = set()
    for rule in RULES:
        m = rule.pattern.search(url)
        if not m or rule.platform in seen:
            continue
        if rule.token(m, url) == SKIP:
            continue
        seen.add(rule.platform)
        out.append(
            Signal(rule.platform, _valid_token(rule.platform, rule.token(m, url)), url, source)
        )
    return out


def rank_platforms(signals: list[Signal]) -> list[PlatformCandidate]:
    cands: dict[str, PlatformCandidate] = {}
    for s in signals:
        c = cands.setdefault(s.platform, PlatformCandidate(s.platform))
        w = SOURCE_WEIGHT.get(s.source, 1)
        c.score += w
        if s.token:
            c.tokens[s.token] += w
        best = c.best_evidence
        if best is None or (
            (s.token is not None, SOURCE_WEIGHT.get(s.source, 1))
            > (best.token is not None, SOURCE_WEIGHT.get(best.source, 1))
        ):
            c.best_evidence = s
    return sorted(cands.values(), key=lambda c: (c.score, bool(c.tokens)), reverse=True)


def detect_boards(urls: list[str]) -> dict[str, str]:
    """Return {board_name: example_url} for external job boards linked from the page."""
    found: dict[str, str] = {}
    for u in urls:
        for name, rx in {**FORBIDDEN_BOARDS, **OTHER_BOARDS}.items():
            if name not in found and rx.search(u):
                found[name] = u
    return found


_CSV_PLATFORM_ALIASES = {
    "zohorecruit": "Zoho Recruit",
    "freshteam": "Freshteam",
    "turbohire": "TurboHire",
    "trakstar hire": "Trakstar Hire",
    "trakstar_hire (recruiterbox)": "Trakstar Hire",
    "klimb": "Klimb",
    "gem": "Gem",
    "ceipal": "Ceipal",
}


def normalize_csv_platform(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip()
    if v.lower() in {"unknown", "not found", "none"}:
        return None
    return _CSV_PLATFORM_ALIASES.get(v.lower(), v)


def canonical_api_endpoint(platform: str, token: str | None) -> str | None:
    """The public endpoint an adapter would call for this platform+token (for the report)."""
    if not token:
        return None
    match platform:
        case "Greenhouse":
            return f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
        case "Lever":
            return f"https://api.lever.co/v0/postings/{token}?mode=json"
        case "Ashby":
            return f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true"
        case "Workable":
            return f"https://apply.workable.com/api/v1/widget/accounts/{token}"
        case "SmartRecruiters":
            return f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
        case "Workday":
            host, tenant, site = token.split("|")
            return f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    return None
