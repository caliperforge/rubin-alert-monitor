import json
import re
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parents[1]
PAGE = (ROOT / "web" / "index.html").read_text()
CHECKS = json.loads((ROOT / "data" / "source_checks.json").read_text())
NOTICE = "not yet checked against source"
RAW = "https://raw.githubusercontent.com/caliperforge/"
CORS = {"Access-Control-Allow-Origin": "*"}
NEAR = {
    "state/latest.json": [{"Temp_Desig": "A11bcde", "Score": 97, "R.A.": 3.5, "Decl.": 10.0, "V": 20.1, "H": 22.0, "NObs": 5,
                           "Arc": 0.5, "Not_Seen_dys": 1.4}],
    "data/views.json": {"polled_at": "2026-12-20T12:00:00Z", "days": [{"day": "2026-12-19", "appeared": 7, "vanished": 5}],
                        "outcomes": {"all_time": {"confirmed_neo": 11, "not_neo": 23, "lost": 31, "unresolved": 3}}},
    "state/headers.json": {},
}
FAR = {"date": "2026-12-20", "sn_on_point": [{"field": "COSMOS", "sn": 10, "on_point": 4}]}
SCORES = {"truth": {"objects": 47}, "totals": {b: {"n": 40, "sn_recall": 0.5} for b in ("fink", "alerce", "lasair")}}
OUTCOMES_PASSED = [c | {"result": "passed"} if c["measure"] == "nw-outcomes" else c for c in CHECKS]


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=ROOT / "web"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


def committed(date):
    return lambda route: route.fulfill(json=[{"commit": {"committer": {"date": date}}}], headers=CORS)


def missing(route):
    route.fulfill(status=404, headers=CORS)


def visit(browser, site, checks, commit):
    page = browser.new_page()
    lookups = []

    def answer(route):
        url = route.request.url
        if url == site + "data/far.json":
            return route.fulfill(json=FAR)
        if url.startswith(site):
            return route.continue_()
        for path, body in NEAR.items():
            if url == RAW + "neo-watch/main/" + path:
                return route.fulfill(json=body, headers=CORS)
        if url == RAW + "rubin-alert-monitor/main/data/scores.json":
            return route.fulfill(json=SCORES, headers=CORS)
        if url == RAW + "rubin-alert-monitor/main/data/source_checks.json":
            return checks(route)
        if url.startswith("https://api.github.com/"):
            lookups.append((urlparse(url).path, parse_qs(urlparse(url).query)["path"][0]))
            return commit(route)
        route.abort()

    page.route("**/*", answer)
    page.goto(site)
    page.wait_for_function("document.querySelector('#nw-funnel svg') && document.querySelector('#sc-table td')"
                           " && /\\d/.test(document.getElementById('cv-point').textContent)")
    page.wait_for_load_state("networkidle")
    return page, lookups


def shown(page):
    return page.eval_on_selector_all("[data-measure]", """es => es.map(e => [e.dataset.measure,
        [...e.children].filter(c => getComputedStyle(c).display !== 'none')
          .map(c => c.matches('.unchecked') ? c.textContent : c.matches('h3, .counts span') ? 'label' : 'number')])""")


def gated(kids):
    return NOTICE in kids and "number" not in kids


def test_every_measure_has_one_entry_with_the_six_keys():
    assert sorted(c["measure"] for c in CHECKS) == sorted(set(re.findall(r'data-measure="([\w-]+)"', PAGE)))
    for c in CHECKS:
        assert set(c) == {"measure", "checked", "method", "sample", "result", "by"}
        assert c["checked"] is None or re.fullmatch(r"\d{4}-\d{2}-\d{2}", c["checked"])


def test_real_checks_show_the_notice_on_every_measure(browser, site):
    checks = lambda route: route.fulfill(path=ROOT / "data" / "source_checks.json", headers=CORS)
    page, lookups = visit(browser, site, checks, committed("2026-12-01T00:00:00Z"))
    states = shown(page)
    assert {m for m, _ in states} == {c["measure"] for c in CHECKS}
    assert [m for m, kids in states if not gated(kids)] == []
    assert page.locator("#counts [data-measure] b").count() == 3
    assert lookups == []
    page.close()


@pytest.mark.parametrize("date", ["2026-12-20T23:59:59Z", "2026-12-21T08:00:00Z"])
def test_passed_outcomes_entry_brings_back_lost_and_funnel_only(browser, site, date):
    checks = lambda route: route.fulfill(json=OUTCOMES_PASSED, headers=CORS)
    page, lookups = visit(browser, site, checks, committed(date))
    states = shown(page)
    assert [kids for m, kids in states if m == "nw-outcomes"] == [["number", "label"], ["label", "number"]]
    assert [m for m, kids in states if m != "nw-outcomes" and not gated(kids)] == []
    assert page.is_visible("#counts [data-measure='nw-outcomes'] b") and page.is_visible("#nw-funnel svg")
    assert sorted(lookups) == [("/repos/caliperforge/neo-watch/commits", p)
                               for p in ("neowatch/mpc.py", "neowatch/outcomes.py", "neowatch/views.py")]
    page.close()


@pytest.mark.parametrize(("checks", "commit", "looked_up"), [
    (lambda route: route.fulfill(json=OUTCOMES_PASSED, headers=CORS), committed("2026-12-22T00:00:00Z"), True),
    (lambda route: route.fulfill(json=OUTCOMES_PASSED, headers=CORS), missing, True),
    (missing, committed("2026-12-01T00:00:00Z"), False),
], ids=["commit-after-check", "commit-lookup-404", "checks-404"])
def test_passed_entry_is_refused_without_a_newer_check(browser, site, checks, commit, looked_up):
    page, lookups = visit(browser, site, checks, commit)
    assert [m for m, kids in shown(page) if not gated(kids)] == []
    assert bool(lookups) == looked_up
    page.close()
