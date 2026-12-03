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


def legend(page):
    return {li.get_attribute("data-label"): int(li.locator(".count").inner_text()) for li in page.locator("#legend li").all()}


def expected(first, unlabelled):
    labels = POINTS["labels"]
    counts = {label: 0 for label in labels if label != "unknown"} | ({"unlabelled": 0} if unlabelled else {})
    for field, fink, seen in zip(POINTS["field"], POINTS["fink"], POINTS["first"]):
        label = "unlabelled" if fink is None or labels[fink] == "unknown" else labels[fink]
        if field == 1 and seen <= first and label in counts:
            counts[label] += 1
    return counts


def test_switcher_counts_match_rows_per_field(browser, site):
    page, _ = loaded(browser, site, 1280, "light")
    buttons = page.locator("[data-field]").all()
    assert [b.get_attribute("data-field") for b in buttons] == ["1", "0", "3", "2"]
    for button, field in zip(buttons, [1, 0, 3, 2]):
        count = button.locator(".count").inner_text()
        assert count == str(POINTS["field"].count(field))
        assert button.inner_text().removesuffix(count).startswith(POINTS["fields"][field]["name"])
    assert page.text_content("#name") == POINTS["fields"][1]["name"]
    assert page.text_content("#centre") == "RA 61.96°, Dec −48.71°"
    page.close()


def test_legend_counts_follow_slider_and_unlabelled(browser, site):
    page, _ = loaded(browser, site, 1280, "light")
    lo, hi = min(POINTS["first"]), max(POINTS["first"])
    assert sum(expected(lo, False).values()) < sum(expected(hi, False).values())
    assert legend(page) == expected(hi, False)
    page.locator("#first").evaluate("(el, v) => { el.value = v; el.dispatchEvent(new Event('input')); }", lo)
    assert legend(page) == expected(lo, False)
    unknown = POINTS["id"].index("EDFS-unknown")
    box = page.locator("#field canvas").bounding_box()
    assert box
    at = (box["x"] + box["width"] * (1 - POINTS["dx"][unknown]) / 2, box["y"] + box["height"] * (1 - POINTS["dy"][unknown]) / 2)
    page.mouse.move(*at)
    assert not page.is_visible("#card")
    page.check("#unlabelled")
    assert legend(page) == expected(lo, True)
    page.mouse.move(*at)
    assert "EDFS-unknown" in page.inner_text("#card")
    page.close()


@pytest.mark.parametrize(("width", "scheme"), LOOKS)
def test_3d_toggle_renders_webgl_canvas(browser, site, width, scheme):
    page, errors = loaded(browser, site, width, scheme)
    page.click("[data-view='3d']")
    page.wait_for_function(
        "[...document.querySelectorAll('#field canvas')].some((c) => !c.hidden && (c.getContext('webgl2') || c.getContext('webgl')))"
    )
    assert errors == []
    page.close()


def test_clicked_point_pins_card(browser, site):
    page, _ = loaded(browser, site, 1280, "light")
    centre = next(
        i for i, (f, x, y) in enumerate(zip(POINTS["field"], POINTS["dx"], POINTS["dy"])) if (f, x, y) == (1, 0, 0)
    )
    canvas = page.locator("#field canvas")
    canvas.click()
    box = canvas.bounding_box()
    assert box
    page.mouse.move(box["x"] + 1, box["y"] + 1)
    assert page.is_visible("#card")
    assert POINTS["id"][centre] in page.inner_text("#card")
    page.close()


@pytest.mark.parametrize(("width", "scheme"), LOOKS)
def test_failed_data_fetch_is_an_error(browser, site, width, scheme):
    page, errors = visit(browser, width, scheme, points=lambda route: route.fulfill(status=404))
    with page.expect_event("pageerror"):
        page.goto(site)
    assert errors
    assert page.text_content("#date") == ""
    page.close()


def test_points_without_fields_is_an_error(browser, site, tmp_path):
    path = tmp_path / "points.json"
    path.write_text(json.dumps({k: v for k, v in POINTS.items() if k != "fields"}))
    page, errors = visit(browser, 1280, "light", points=lambda route: route.fulfill(path=path))
    with page.expect_event("pageerror"):
        page.goto(site)
    assert errors
    assert page.text_content("#date") == ""
    page.close()


AGES = [0, 7, 14, 30, 60, 100, 150, 200, 300]
BINS = ["0–6", "7–13", "14–29", "30–59", "60–99", "100–149", "150–199", "200–299", "300+"]


def labelled(broker):
    return {i for i, label in enumerate(POINTS[broker]) if label is not None and POINTS["labels"][label] != "unknown"}


@pytest.mark.parametrize(("width", "scheme"), LOOKS)
def test_age_columns_fill_to_100_percent(browser, site, width, scheme):
    page, errors = loaded(browser, site, width, scheme)
    counts = [0] * len(AGES)
    for i in labelled("fink"):
        counts[sum(POINTS["days"][i] >= edge for edge in AGES) - 1] += 1
    columns = page.eval_on_selector_all(
        "#ages .column",
        """cs => cs.map((c) => [
            c.dataset.bin,
            Number(c.dataset.n),
            c.querySelector('.bar').getBoundingClientRect().height,
            [...c.querySelectorAll('.bar > div')].reduce((sum, d) => sum + d.getBoundingClientRect().height, 0),
        ])""",
    )
    assert [c[0] for c in columns] == BINS
    assert [c[1] for c in columns] == counts
    assert all(counts)
    for _, _, bar, segments in columns:
        assert segments == pytest.approx(bar, abs=1)
    field, charts = page.locator("#field").bounding_box(), page.locator("#charts").bounding_box()
    assert field and charts
    assert charts["y"] >= field["y"] + field["height"]
    assert errors == []
    page.close()


def test_flow_both_supernova_count_matches_fixture(browser, site):
    page, _ = loaded(browser, site, 1280, "light")
    sn = POINTS["labels"].index("sn")
    both = sum(f == a == sn for f, a in zip(POINTS["fink"], POINTS["alerce"]))
    assert page.text_content("#flow [data-from='sn'][data-to='sn'] text") == str(both)
    bands = page.eval_on_selector_all("#flow [data-n]", "gs => gs.map((g) => Number(g.dataset.n))")
    assert sum(bands) == len(labelled("fink") & labelled("alerce"))
    page.close()
