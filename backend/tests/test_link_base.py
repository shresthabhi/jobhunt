"""Google's careers page sets <base href>, so its relative job links do not start at the page URL."""

from jobhunt.adapters.generic_browser import HTMLParser, link_base
from jobhunt.discovery.platforms import detect_signals

PAGE = "https://example.com/about/careers/results/?page=2"


def test_base_href_wins_over_the_page_address():
    tree = HTMLParser('<head><base href="/about/careers/applications/"></head>')
    assert link_base(tree, PAGE) == "https://example.com/about/careers/applications/"


def test_without_base_href_the_page_address_is_used():
    assert link_base(HTMLParser("<p>jobs</p>"), PAGE) == PAGE


def test_keka_asset_host_is_not_a_company():
    assert detect_signals("https://cdn.keka.com/careers/embed.js", "script") == []
    assert detect_signals("https://acme.keka.com/careers", "link")[0].token == "acme"
