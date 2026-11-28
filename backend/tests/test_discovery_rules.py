import pytest

from jobhunt.discovery.jobjson import find_job_list
from jobhunt.discovery.platforms import detect_boards, detect_signals, rank_platforms


@pytest.mark.parametrize(
    "url,platform,token",
    [
        ("https://boards.greenhouse.io/razorpaysoftwareprivatelimited/jobs/123", "Greenhouse",
         "razorpaysoftwareprivatelimited"),
        ("https://boards.greenhouse.io/embed/job_board?for=groww&b=x", "Greenhouse", "groww"),
        ("https://job-boards.greenhouse.io/embed/job_board/js?for=druva", "Greenhouse", "druva"),
        ("https://jobs.lever.co/cred/abc-123", "Lever", "cred"),
        ("https://api.lever.co/v0/postings/meesho?mode=json", "Lever", "meesho"),
        ("https://jobs.ashbyhq.com/atlan", "Ashby", "atlan"),
        ("https://apply.workable.com/amagi/j/ABC123/", "Workable", "amagi"),
        ("https://jobs.smartrecruiters.com/Nagarro1/744000", "SmartRecruiters", "Nagarro1"),
        ("https://fiserv.wd5.myworkdayjobs.com/en-US/EXT/job/x", "Workday",
         "fiserv.wd5.myworkdayjobs.com|fiserv|EXT"),
        ("https://genpact.wd108.myworkdayjobs.com/wday/cxs/genpact/External_Careers/jobs",
         "Workday", "genpact.wd108.myworkdayjobs.com|genpact|External_Careers"),
        ("https://acme.darwinbox.in/ms/candidate/careers", "Darwinbox", "acme.darwinbox.in"),
        ("https://acme.keka.com/careers/", "Keka", "acme"),
        ("https://careers.kula.ai/acme", "Kula", "acme"),
        ("https://acme.zohorecruit.in/jobs/Careers", "Zoho Recruit", "acme.zohorecruit.in"),
        ("https://career10.successfactors.com/career?company=acmeP&lang=en", "SAP SuccessFactors",
         "career10.successfactors.com|acmeP"),
        ("https://eeho.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/jobs",
         "Oracle HCM", "eeho.fa.us2.oraclecloud.com|CX_1"),
        ("https://acme.eightfold.ai/careers?domain=acme.com", "Eightfold", "acme"),
    ],
)  # fmt: skip
def test_detect_platform_and_token(url, platform, token):
    sigs = detect_signals(url, "link")
    assert [(s.platform, s.token) for s in sigs] == [(platform, token)]


def test_workday_locale_only_has_no_token():
    sigs = detect_signals("https://acme.wd1.myworkdayjobs.com/en-US", "link")
    assert sigs[0].platform == "Workday" and sigs[0].token is None


def test_marketing_domains_not_detected():
    assert detect_signals("https://www.darwinbox.com/", "link") == []
    assert detect_signals("https://www.greenhouse.com/", "link") == []


def test_network_evidence_outranks_footer_link():
    sigs = detect_signals("https://jobs.lever.co/acme", "link") + detect_signals(
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs", "network"
    )
    assert rank_platforms(sigs)[0].platform == "Greenhouse"


def test_external_boards():
    found = detect_boards(
        ["https://www.linkedin.com/company/acme/jobs/", "https://www.linkedin.com/company/acme"]
    )
    assert list(found) == ["LinkedIn"]


def test_job_json_heuristic():
    assert find_job_list({"jobs": [{"title": "SDE", "location": "Pune"}]})[0] == "$.jobs"
    lever = [{"text": "SDE", "hostedUrl": "h", "applyUrl": "a", "categories": {}}]
    assert find_job_list(lever)[0] == "$"
    assert find_job_list({"menu": [{"name": "Home", "url": "/"}]}) is None


def test_robots_longest_match_wins():
    from protego import Protego

    rp = Protego.parse("User-agent: *\nDisallow: /\nAllow: /careers\n")
    assert rp.can_fetch("https://x.keka.com/careers/", "jobhunt-personal")
    assert not rp.can_fetch("https://x.keka.com/admin", "jobhunt-personal")


def test_eightfold_on_custom_domain():
    sigs = detect_signals(
        "https://jobs.amdocs.com/api/pcsx/search?domain=amdocs.com&query=&start=0", "network"
    )
    assert [(s.platform, s.token) for s in sigs] == [("Eightfold", "jobs.amdocs.com|amdocs.com")]


def test_job_json_rejects_cms_content():
    blog = {"posts": [{"id": 1, "title": "Our funding", "date": "2026-01-01", "categories": []}]}
    assert find_job_list(blog, url="https://x.com/api/posts") is None
    news = [{"id": 1, "title": "x", "description": "y", "picture": "z"}]
    assert find_job_list(news, url="https://x.com/api/media") is None


def test_job_json_endpoint_named_jobs_needs_only_title():
    wp = [{"id": 1, "title": {"rendered": "Growth Manager"}, "date": "2026-01-01"}]
    assert find_job_list(wp, url="https://x.com/wp-json/wp/v2/jobpost") is not None


def test_job_list_beats_longer_facet_list():
    payload = {
        "facets": {"country": [{"id": i, "name": f"C{i}", "type": "country"} for i in range(30)]},
        "data": [
            {"name": "SDE", "city": "Pune", "department": "Eng"},
            {"name": "QA", "city": "Hyderabad", "department": "Eng"},
        ],
    }
    path, items = find_job_list(payload, url="https://x.com/api/jobs/search")
    assert path == "$.data" and len(items) == 2


def test_people_stories_are_not_jobs():
    stories = [{"id": 1, "name": "A Person", "location": "Bhopal", "story": "..."}]
    assert find_job_list(stories, url="https://x.com/api/whycg/women-stories") is None


def test_mynexthire_reqlist():
    data = {"reqDetailsBOList": [{"reqId": 1, "reqTitle": "PM", "expMin": 3, "expMax": 7}]}
    assert find_job_list(data, url="https://x.mynexthire.com/employer/careers/reqlist/get")


def test_parsers_never_guess():
    from jobhunt.adapters.base import (
        parse_experience,
        parse_human_date,
        parse_location,
        parse_salary_text,
    )  # fmt: skip

    assert parse_human_date("05/06/2026") is None  # d/m vs m/d ambiguous
    assert str(parse_human_date("5 Nov 2026")) == "2026-11-05"
    assert parse_location("30 Vesey Street New York, NEW YORK, United States").city is None
    loc = parse_location("Bengaluru, Karnataka, India")
    assert (loc.city, loc.state, loc.country) == ("Bengaluru", "Karnataka", "India")
    assert parse_salary_text("Competitive").min is None
    s = parse_salary_text("12-18 LPA")
    assert (s.min, s.max, s.currency, s.period) == (1_200_000, 1_800_000, "INR", "year")
    assert parse_experience("We have 10 years of history") == (None, None, None)
    assert parse_experience("3-5 years of experience in Go")[1:] == (3.0, 5.0)


def test_location_suffix_and_entities():
    from jobhunt.adapters.base import parse_location, plain

    loc = parse_location("New Delhi (Remote)")
    assert (loc.city, loc.country, loc.workplace_type) == ("New Delhi", "India", "remote")
    assert plain("Field Sales Engineer &#8211; Actual User") == "Field Sales Engineer – Actual User"
