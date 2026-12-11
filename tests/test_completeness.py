import csv

import pytest

from alert_monitor import completeness, ingest, truthfirst

AT = "2026-12-05T06:00:00Z"
BROKERS = ["fink", "alerce", "antares", "lasair"]
CONFIG = ingest.load_config()


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "test-token")


def row(name, ra, dec, kind="", discovered="2026-12-04 00:00:00.000"):
    return {
        "name": name, "ra": str(ra), "dec": str(dec), "type": kind, "redshift": "",
        "discoverydate": discovered, "lastmodified": discovered,
    }


def answering(records=(), asked=None):
    def look(ra, dec, at, fetch, spent):
        if asked is not None:
            asked.append((ra, dec))
        return list(records), None

    return look


def raising(ra, dec, at, fetch, spent):
    raise ConnectionError("refused")


def run(tmp_path, rows, **looks):
    sources = {b: (looks.get(b, answering()), None) for b in BROKERS}
    completeness.run(rows, AT, tmp_path, sources)
    with (tmp_path / "completeness.csv").open(newline="") as f:
        return list(csv.DictReader(f)), (tmp_path / "completeness.md").read_text().splitlines()


def daily(tmp_path, rows, asked=None):
    completeness.daily(rows, AT, tmp_path, {b: (answering(asked=asked), None) for b in BROKERS})
    return sorted(p.name for p in tmp_path.iterdir())


def test_daily_19_box_objects_since_live_prints_and_writes_nothing(tmp_path, capsys):
    asked = []
    assert daily(tmp_path, [row(f"d{i}", 310.0 + i, 10.0) for i in range(19)], asked) == []
    assert capsys.readouterr().out == "completeness: 19/20 DECam-box objects since 2026-12-03, not run\n"
    assert asked == []


def test_daily_20_box_objects_since_live_writes_both_files(tmp_path, capsys):
    assert daily(tmp_path, [row(f"d{i}", 310.0 + i, 10.0) for i in range(20)]) == ["completeness.csv", "completeness.md"]
    assert capsys.readouterr().out == ""


def test_daily_counts_box_rows_from_live_only_edges_included(tmp_path, capsys):
    rows = [row(f"d{i}", 310.0 + i, 10.0, discovered="2026-12-03 00:00:00.000") for i in range(19)]
    rows += [row("early", 320.0, 15.0, discovered="2026-12-02 23:59:59.000"), row("out", 320.0, 30.0), row("lsst", 150.5, 2.5)]
    assert daily(tmp_path, rows) == []
    assert capsys.readouterr().out == "completeness: 19/20 DECam-box objects since 2026-12-03, not run\n"
    assert daily(tmp_path, rows + [row("edge", 308.5, 26.5)]) == ["completeness.csv", "completeness.md"]


def test_area_box_edge_lsstcam_field_and_outside_both():
    assert completeness.area(308.5, 26.5, CONFIG) == "DECam"
    assert completeness.area(150.5, 2.5, CONFIG) == "LSSTCam"
    assert completeness.area(320.0, 30.0, CONFIG) is None
    assert completeness.area(200.0, -60.0, CONFIG) is None


def test_decam_field_never_makes_lsstcam():
    wide = {"radius": 20 * 3600, "fields": [f for f in CONFIG["fields"] if f["name"] == "DECam-320+15"]}
    assert completeness.area(320.0, 30.0, wide) is None


def test_discovery_cutoff_leaves_out_2026_11_04(tmp_path):
    asked = []
    rows = [row("old", 320.0, 15.0, discovered="2026-11-04 23:59:59.000"), row("new", 321.0, 15.0, discovered="2026-11-05 00:00:00.000")]
    results, _ = run(tmp_path, rows, fink=answering(asked=asked))
    assert [r["name"] for r in results] == ["new"]
    assert asked == [(321.0, 15.0)]


def test_alert_before_templates_live_is_not_counted(tmp_path):
    early = answering([{"t_last": "2026-12-02T23:59:59.000Z", "template_instrument": "DECam"}])
    results, _ = run(tmp_path, [row("a", 320.0, 15.0)], fink=early)
    assert (results[0]["alert"], results[0]["template_instrument"]) == ("no", "")
    live = answering([{"t_last": "2026-12-03T00:00:00.000Z"}])
    results, _ = run(tmp_path, [row("a", 320.0, 15.0)], fink=live)
    assert results[0]["alert"] == "yes"


def test_window_rows_split_by_discovery_and_keep_the_floor(tmp_path):
    rows = [row(f"b{i}", 310.0 + i, 10.0, discovered="2026-12-02 12:00:00.000") for i in range(10)]
    rows += [row(f"f{i}", 310.0 + i, 12.0, discovered="2026-12-03 00:00:00.000") for i in range(10)]
    _, md = run(tmp_path, rows)
    assert "| DECam | from 2026-11-05 | all | 20 | 0 | 20 | 0 | 0% |" in md
    assert "| DECam | before 2026-12-03 | all | 10 | 0 | 10 | 0 |  |" in md
    assert "| DECam | from 2026-12-03 | all | 10 | 0 | 10 | 0 |  |" in md


def test_share_blank_under_20_objects_and_shown_at_20(tmp_path):
    rows = [row(f"d{i}", 310.0 + i, 10.0) for i in range(19)]
    rows += [row(f"l{i}", 150.0 + i / 100, 2.2, "SN Ia") for i in range(20)]

    def look(ra, dec, at, fetch, spent):
        return ([{"t_last": "2026-12-04T00:00:00.000Z"}] if ra < 150.045 else []), None

    _, md = run(tmp_path, rows, fink=look)
    assert "| DECam | from 2026-11-05 | all | 19 | 0 | 19 | 0 |  |" in md
    assert "| DECam | from 2026-11-05 | none | 19 | 0 | 19 | 0 |  |" in md
    assert "| LSSTCam | from 2026-11-05 | all | 20 | 5 | 15 | 0 | 25% |" in md
    assert "| LSSTCam | from 2026-11-05 | SN Ia | 20 | 5 | 15 | 0 | 25% |" in md


def test_raising_broker_gives_unknown_not_no(tmp_path):
    results, md = run(tmp_path, [row("a", 320.0, 15.0)], antares=raising)
    assert (results[0]["alert"], results[0]["errors"]) == ("unknown", "antares: ConnectionError: refused")
    assert "| DECam | from 2026-11-05 | all | 1 | 0 | 0 | 1 |  |" in md


def test_template_instrument_and_reliability_gathered_across_brokers(tmp_path):
    fink = answering([{"t_last": "2026-12-04T00:00:00.000Z", "template_instrument": "DECam", "reliability": 0.91}])
    antares = answering([{"t_last": "2026-12-04T00:00:00.000Z", "template_instrument": "LSSTCam", "reliability": 0.85}])
    results, _ = run(tmp_path, [row("a", 320.0, 15.0)], fink=fink, antares=antares)
    r = results[0]
    assert (r["alert"], r["template_instrument"], r["reliability"], r["errors"]) == ("yes", "DECam|LSSTCam", "0.91", "")


def test_limit_asks_and_writes_one_kept_row(tmp_path):
    asked = []
    sources = {b: (answering(asked=asked), None) for b in BROKERS}
    completeness.run([row("a", 320.0, 15.0), row("b", 321.0, 15.0)], AT, tmp_path, sources, {**CONFIG, "limit": 1})
    with (tmp_path / "completeness.csv").open(newline="") as f:
        assert [r["name"] for r in csv.DictReader(f)] == ["a"]
    assert asked == [(320.0, 15.0)] * len(BROKERS)


def test_each_broker_asked_once_per_object_at_radius_in_one_call(tmp_path, monkeypatch):
    asked = {b: [] for b in BROKERS}
    calls = []
    ask = truthfirst._ask
    monkeypatch.setattr(truthfirst, "_ask", lambda *args: calls.append(1) or ask(*args))

    def cone(broker):
        def fetch(field, config):
            asked[broker].append((field["ra"], config["radius"]))
            return []

        return fetch

    def antares(query, limit):
        asked["antares"].append(query["query"]["bool"]["filter"][0]["sky_distance"]["radius"])
        return []

    def lasair(endpoint, params, token):
        asked["lasair"].append(endpoint)
        return []

    fetches = {"fink": cone("fink"), "alerce": cone("alerce"), "antares": antares, "lasair": lasair}
    sources = {b: (truthfirst.SOURCES[b][0], fetches[b]) for b in BROKERS}
    completeness.run([row("a", 320.0, 15.0), row("b", 150.5, 2.5)], AT, tmp_path, sources)
    assert len(calls) == len(BROKERS)
    assert asked["fink"] == asked["alerce"] == [(320.0, 2), (150.5, 2)]
    assert asked["antares"] == [f"{2 / 3600} degree"] * 2
    assert asked["lasair"] == ["query/"] * 2
