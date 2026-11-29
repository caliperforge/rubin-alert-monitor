import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parents[1]
FIX = ROOT / "tests" / "fixtures" / "site"
POINTS = json.loads((FIX / "points.json").read_text())
LOOKS = [(390, "light"), (390, "dark"), (1280, "light"), (1280, "dark")]
BACKGROUND = {"light": "rgb(255, 255, 255)", "dark": "rgb(18, 18, 18)"}


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=ROOT / "site"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/index.html"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


def visit(browser, width, scheme, points=lambda route: route.fulfill(path=FIX / "points.json")):
    page = browser.new_page(viewport={"width": width, "height": 800}, color_scheme=scheme)
    errors = []
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("pageerror", lambda error: errors.append(error.message))
    page.route("**/data/views.json", lambda route: route.fulfill(path=FIX / "views.json"))
    page.route("**/data/points.json", points)
    return page, errors


def loaded(browser, site, width, scheme):
    page, errors = visit(browser, width, scheme)
    page.goto(site)
    page.wait_for_function("document.getElementById('date').textContent")
    return page, errors


@pytest.mark.parametrize(("width", "scheme"), LOOKS)
def test_shell_loads_with_no_errors(browser, site, width, scheme):
    page, errors = loaded(browser, site, width, scheme)
    assert page.text_content("#date") == "2026-11-27"
    assert page.text_content("#objects") == str(len(POINTS["id"]))
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") == BACKGROUND[scheme]
    assert errors == []
    page.close()


@pytest.mark.parametrize(("width", "scheme"), LOOKS)
def test_panel_beside_field_when_wide_below_when_narrow(browser, site, width, scheme):
    page, _ = loaded(browser, site, width, scheme)
    field, panel = page.locator("#field").bounding_box(), page.locator("#panel").bounding_box()
    assert field and panel
    if width == 1280:
        assert panel["x"] >= field["x"] + field["width"]
    else:
        assert panel["y"] >= field["y"] + field["height"]
        assert panel["x"] < field["x"] + field["width"]
    page.close()


@pytest.mark.parametrize(("width", "scheme"), LOOKS)
def test_failed_data_fetch_is_an_error(browser, site, width, scheme):
    page, errors = visit(browser, width, scheme, points=lambda route: route.fulfill(status=404))
    with page.expect_event("pageerror"):
        page.goto(site)
    assert errors
    assert page.text_content("#date") == ""
    page.close()
