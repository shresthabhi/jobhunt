"""Skill-based category and seniority level for a job, from what the source states.

Category: the title first, then the department; a title with no skill words stays
"Other / unclear from title". Level: an intern/trainee title, then the job's experience field
(<2 yrs junior, 2-5 mid, 6+ senior), then title words, then years stated in the description;
otherwise "Unclear". Nothing is estimated beyond these rules.
"""

from __future__ import annotations

import re
from functools import lru_cache

# Order matters: first match wins. Patterns are matched against the lower-cased title.
CATEGORIES = [
    (
        "Cybersecurity",
        r"secur|cyber|soc analyst|\bsiem\b|\biam\b|identity (and|&) access|penetration|\bvapt\b|threat|forensic|\bgrc\b|infosec|firewall|zscaler|\bdlp\b",
    ),
    (
        "Data, Analytics & AI/ML",
        r"\bdata\b|machine learning|\bml\b|\bai\b|\bgen ?ai\b|artificial intelligence|deep learning|\bnlp\b|computer vision|\bllm|analytics|\banalyst\b.*\b(data|bi|mis|reporting)|\bbi\b|power ?bi|tableau|databricks|snowflake|\betl\b|big data|spark|data scien|statistic|\bmis\b|research scientist|applied scientist|mlops",
    ),
    (
        "Cloud, DevOps & Infrastructure",
        r"devops|\bsre\b|site reliability|cloud|\baws\b|azure|\bgcp\b|kubernetes|platform engineer|infrastructure|\binfra\b|network|\bnoc\b|system admin|sysadmin|linux|windows admin|storage|vmware|citrix|database admin|\bdba\b|middleware|observability|devsecops|\bunix\b",
    ),
    (
        "Enterprise Apps & ERP (SAP/Oracle/Salesforce…)",
        r"\bsap\b|s/4|s4 ?hana|\babap\b|oracle (ebs|fusion|apps|hcm|erp|cloud|financ)|salesforce|\bsfdc\b|servicenow|workday|dynamics 365|\bd365\b|\bcrm\b|\berp\b|peoplesoft|guidewire|pega|mulesoft|appian|outsystems|siebel|\bjde\b|netsuite|successfactors|\bhcm\b|veeva|sitecore|adobe experience|\baem\b",
    ),
    (
        "QA & Testing",
        r"\bqa\b|quality assurance|\btest|\bsdet\b|automation tester|manual tester|validation engineer|verification",
    ),
    (
        "Hardware, Embedded & Semiconductors",
        r"embedded|firmware|\bvlsi\b|\basic\b|\bfpga\b|\brtl\b|physical design|analog|\bdft\b|silicon|semiconductor|hardware|\bpcb\b|board design|layout engineer|\bsoc\b|mixed signal|circuit|\bcad\b engineer|post.?silicon|pre.?silicon|signal integrity|\brf\b|antenna|electronics|autosar|\bcan\b protocol|bsp\b|device driver|kernel",
    ),
    (
        "Core Engineering (Mech/Elec/Mfg/Civil)",
        r"mechanical|electrical engineer|civil|manufactur|production engineer|process engineer|plant|maintenance engineer|quality engineer|\bhvac\b|design engineer|cae\b|\bcfd\b|piping|instrumentation|automotive|vehicle|battery|power electronics|solar|commissioning|installation|field service engineer|service engineer|structural|tool ?room|welding|cnc|robotics engineer|\bplc\b|scada",
    ),
    (
        "Software Engineering",
        r"software|developer|development engineer|software development|\bdev\b|programm|\bsde\b|\bswe\b|engineer.*(backend|frontend|full ?stack)|backend|back-end|frontend|front-end|full ?stack|\bjava\b|python|\.net|dotnet|golang|\bgo\b developer|node|react|angular|\bvue\b|javascript|typescript|\bios\b|android|mobile|flutter|kotlin|swift|\bc\+\+|\bc#|scala|ruby|\bphp\b|microservice|\bapi\b|mainframe|cobol|\bui\b developer|web developer|technical lead|tech lead|architect|member of technical staff|\bmts\b|applications? engineer|engineering manager|\bsoftware\b|coder",
    ),
    (
        "Product & Program Management",
        r"product manag|product owner|\bproduct\b (lead|head|director|analyst|specialist)|program manag|project manag|\bpmo\b|scrum master|delivery manag|release manag|technical program|\btpm\b|agile coach|project lead|project coordinator|engagement manag",
    ),
    (
        "Design (UX/UI/Creative)",
        r"\bux\b|\bui\b|user experience|product design|visual design|graphic|interaction design|designer|creative|illustrat|motion|video edit|animator|\bart\b director",
    ),
    (
        "IT Support & Service Desk",
        r"service desk|service management|help ?desk|desktop support|it support|technical support|support engineer|\bl[12]\b support|application support|production support|end user|it operations|it administrator|it executive|it engineer|deskside|\bitsm\b|incident manag",
    ),
    (
        "Customer Experience & Support",
        r"customer (success|support|service|experience|care|relationship)|client (success|service|support)|\bcx\b|contact cent|call cent|voice process|non.?voice|chat (process|support)|cust\.? support|customer|onboarding specialist|implementation (specialist|consultant|manager)|collections?\b|tele.?caller",
    ),
    (
        "Sales & Business Development",
        r"\bsales\b|account manag|relationship manag|business develop|\bbd\b|\bbdm\b|\bbde\b|account executive|key account|presales|pre-sales|solution consultant|inside sales|channel partner|alliances|territory|area manager|revenue|go.to.market|\bgtm\b|demand gen|lead gen|partnerships?|merchant acqui|field sales|retail sales|store manager|retail associate",
    ),
    (
        "Marketing, Content & Comms",
        r"marketing|brand|content|\bseo\b|\bsem\b|social media|communications?\b|\bpr\b|public relations|copywrit|editor|writer|growth|performance market|campaign|events?\b|community",
    ),
    (
        "Finance, Accounting & Risk",
        r"financ|record to (report|analy[sz]e)|\br2r\b|\bp2p\b|procure to pay|order to cash|\bo2c\b|general ledger|\bgl\b|accounts?\b|account(ant|ing|s payable|s receivable)|\bfp&a\b|audit|\btax|treasury|controller|payroll|credit|underwrit|\brisk\b|actuar|invest|\bkyc\b|\baml\b|fraud|billing|reconcil|\bcfo\b|chartered|\bca\b|cost account|compliance|regulatory|insurance|claims|loan|banking|wealth|equity|portfolio",
    ),
    (
        "Legal",
        r"legal|counsel|lawyer|attorney|paralegal|company secretary|contract manag|privacy|intellectual property|patent",
    ),
    (
        "HR & Talent",
        r"\bhr\b|human resource|talent|recruit|people (partner|operations|team)|hrbp|learning (and|&) development|\bl&d\b|training|trainer|compensation|benefits|employee (relations|experience)|payroll|onboarding|workforce",
    ),
    (
        "Operations, Supply Chain & Logistics",
        r"operations?\b|supply chain|logistic|procurement|purchase|sourcing|vendor|warehouse|inventory|fleet|transport|delivery (associate|executive|partner)|dispatch|planning|planner|scheduler|facilit|admin(istrat)|office|back office|process (associate|executive|specialist|lead)|transaction|fulfil|store|category manag|merchandis|\bscm\b|import|export|customs|shipping",
    ),
    (
        "Consulting & Business Analysis",
        r"consult|business analyst|functional analyst|\bba\b|strategy|transformation|advisory|process excellence|six sigma|lean|business excellence|analyst",
    ),
]
CAT_RX = [(n, re.compile(p)) for n, p in CATEGORIES]
OTHER = "Other / unclear from title"


@lru_cache(maxsize=100_000)  # titles repeat a lot; the rules are pure
def category(title: str | None, dept: str | None) -> str:
    t = (title or "").lower()
    for name, rx in CAT_RX:
        if rx.search(t):
            return name
    d = (dept or "").lower()
    if d:
        for name, rx in CAT_RX:
            if rx.search(d):
                return name
    if re.search(r"engineer|engineering|technical|technology|\bit\b", t + " " + d):
        return "Software Engineering"  # generic engineering title at a tech company
    return OTHER


SENIOR = re.compile(
    r"\bsenior\b|\bsr\.?\b|\blead\b|\bprincipal\b|\bstaff\b|\barchitect\b|\bmanager\b|\bhead\b|\bdirector\b|"
    r"\bvp\b|vice president|\bchief\b|\bdistinguished\b|\bfellow\b|\bavp\b|\bsvp\b|\bevp\b|\bcto\b|\bcfo\b|"
    r"\b(iii|iv|v)\b|\b(sde|swe|engineer|developer|analyst)[ -]?(3|4|5)\b|"
    r"\bexpert\b|\bspecialist ii+\b|\bsupervisor\b|\bpartner\b|\bmts\b|member of technical staff"
)
JUNIOR = re.compile(
    r"\bintern(ship)?\b|\btrainee\b|\bapprentice|\bfresher|\bgraduate\b|\bgrad\b|\bjunior\b|\bjr\.?\b|"
    r"\bentry\b|\bcampus\b|\bassociate\b(?! (director|manager|vice|partner|principal|architect|lead))|"
    r"\b(i)\b|\b(sde|swe|engineer|developer|analyst)[ -]?1\b|\bexecutive\b|"
    r"\bassistant\b(?! (manager|director|vice))|\bcoordinator\b|\bagent\b|\btechnician\b|\boperator\b"
)
MID = re.compile(
    r"\b(ii)\b|\b(sde|swe|engineer|developer|analyst)[ -]?2\b|\bspecialist\b|\bconsultant\b"
)


EXP_RX = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:-|–|to)\s*\d{1,2}\s*\+?\s*(?:years|yrs)"
    r"|(\d{1,2})\s*\+\s*(?:years|yrs)"
    r"|(?:minimum|min\.?|at least|atleast)\s*(?:of\s*)?(\d{1,2})\s*(?:years|yrs)"
    r"|(\d{1,2})\s*(?:years|yrs)\s*(?:of\s*)?(?:\w+\s*){0,4}?(?:experience|exp\b)",
    re.I,
)


def exp_from_text(text: str | None):
    """Minimum years stated in the description ('3+ years', '5-8 years', 'minimum 4 years')."""
    if not text:
        return None
    m = EXP_RX.search(text)
    if not m:
        return None
    v = next(int(g) for g in m.groups() if g is not None)
    return v if v <= 30 else None


def level(title: str | None, exp_min, exp_max, desc: str | None = None) -> tuple[str, str]:
    """-> (level, basis). Order: intern/trainee title; the job's experience field; title words;
    years stated in the description; else 'Unclear' (never guessed)."""
    t = (title or "").lower()
    if re.search(r"\bintern(ship)?\b|\btrainee\b|\bapprentice|\bfresher|\bcampus\b", t):
        return "Junior", "title"
    if exp_min is not None:
        return _by_years(exp_min), "experience field"
    if re.search(r"\b(assistant|asst\.?|deputy)\s+manager\b", t):
        return "Mid", "title"
    if JUNIOR.search(t) and not SENIOR.search(t):
        return "Junior", "title"
    if SENIOR.search(t):
        return "Senior", "title"
    if MID.search(t):
        return "Mid", "title"
    e = exp_from_text(desc)
    if e is not None:
        return _by_years(e), "description"
    return "Unclear", "none"


def _by_years(y: float) -> str:
    return "Junior" if y < 2 else "Mid" if y < 6 else "Senior"
