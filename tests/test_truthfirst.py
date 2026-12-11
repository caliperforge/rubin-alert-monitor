import gzip
import json
from pathlib import Path

import pytest

from alert_monitor import merge, tns, truthfirst
from alert_monitor.sources import pittgoogle

ROOT = Path(__file__).parents[1]
CONESEARCH = json.loads((ROOT / "tests" / "fixtures" / "conesearch.json").read_text())
ALERCE = json.loads((ROOT / "tests" / "fixtures" / "alerce_field.json").read_text())
QUERY = json.loads((ROOT / "tests" / "fixtures" / "lasair_query.json").read_text())
FINK = next(rows for rows in CONESEARCH.values() if rows)[0]
AT = "2026-12-04T06:00:00Z"
BROKERS = ["fink", "alerce", "antares", "lasair"]


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "test-token")


def row(name, ra, kind="", discovered="2026-12-01 00:00:00.000", reporting="Rubin", source=""):
    return {
        "name": name, "ra": str(ra), "dec": "-30.0", "type": kind, "redshift": "", "discoverydate": discovered,
        "lastmodified": discovered, "reporting_group": reporting, "source_group": source,
    }


def sources(asked, **fetches):
    def fink(field, config):
        asked["fink"].append((field["ra"], config["radius"]))
        return [{**FINK, "r:ra": field["ra"], "r:dec": field["dec"]}]

    def alerce(field, config):
        asked["alerce"].append((field["ra"], config["radius"]))
        return [{**ALERCE[0], "meanra": field["ra"], "meandec": field["dec"]}]

    def antares(query, limit):
        asked["antares"].append(query["query"]["bool"]["filter"][0]["sky_distance"]["radius"])
        return []

    def lasair(endpoint, params, token):
        asked["lasair"].append(endpoint)
        return QUERY[:1]

    defaults = {"fink": fink, "alerce": alerce, "antares": antares, "lasair": lasair}
    return {b: (truthfirst.SOURCES[b][0], fetches.get(b, defaults[b])) for b in BROKERS}


def pitt(calls):
    def fetch(sql, ids, since):
        calls.append((sql, ids))
        return [{"diaObjectId": ids[0], "predicted_class": 0, "prob_class0": 0.9, "prob_class1": 0.1}] if sql == pittgoogle.SUPERNNOVA else []

    return fetch


def run(out, rows, at=AT, pitt_calls=None, limit=None, **fetches):
    asked = {b: [] for b in BROKERS}
    truthfirst.run(rows, at, out, sources(asked, **fetches), pitt([] if pitt_calls is None else pitt_calls), limit)
    return json.loads((out / f"{at[:10]}.header.json").read_text()), asked


def test_rubin_in_either_group_is_picked_and_neither_is_left_out(tmp_path):
    rows = [row("a", 10, "SN Ia"), row("b", 11, "SN II", reporting="ZTF", source="Rubin"), row("c", 12, "SN Ia", reporting="ZTF", source="ATLAS")]
    header, asked = run(tmp_path, rows)
    assert header["classified"] == 2
    assert [ra for ra, _ in asked["fink"]] == [ra for ra, _ in asked["alerce"]] == [10.0, 11.0]
    assert (len(asked["antares"]), asked["lasair"].count("query/")) == (2, 2)


def test_every_classified_object_asked_of_every_broker_on_every_run(tmp_path):
    rows = [row(n, 10 + i, "SN Ia") for i, n in enumerate("abc")]
    for at in (AT, "2026-12-05T06:00:00Z"):
        header, asked = run(tmp_path, rows, at)
        assert asked["fink"] == asked["alerce"] == [(10.0, 2), (11.0, 2), (12.0, 2)]
        assert asked["antares"] == [f"{2 / 3600} degree"] * 3
        assert asked["lasair"] == ["query/"] * 3
        assert {b: header["brokers"][b]["asked"] for b in BROKERS} == dict.fromkeys(BROKERS, 3)


@pytest.mark.parametrize(("previous", "fink", "after", "cycle"), [("u1", [1, 2], "u3", 3), ("u4", [4], None, 5)])
def test_unclassified_batch_resumes_newest_first_at_previous_next(tmp_path, monkeypatch, previous, fink, after, cycle):
    monkeypatch.setattr(truthfirst, "UNCLASSIFIED", 2)
    order = [3, 0, 4, 1, 2]
    rows = [row("c", 9, "SN Ia")] + [row(f"u{k}", 20 + k, discovered=f"2026-11-{30 - k} 00:00:00.000") for k in order]
    for day, name in [("2026-12-02", "u0"), ("2026-12-03", previous), ("2026-12-04", "u2")]:
        (tmp_path / f"{day}.header.json").write_text(json.dumps({"brokers": {"fink": {"next": name}, "lasair": {"next": "gone"}}}))
    header, asked = run(tmp_path, rows)
    assert [ra for ra, _ in asked["fink"]] == [9.0] + [20.0 + k for k in fink]
    assert [ra for ra, _ in asked["alerce"]] == [9.0, 20.0, 21.0]
    assert (header["brokers"]["fink"]["next"], header["brokers"]["fink"]["cycle_days"]) == (after, cycle)
    assert {b: header["brokers"][b]["next"] for b in ["alerce", "antares", "lasair"]} == dict.fromkeys(["alerce", "antares", "lasair"], "u2")
    assert header["brokers"]["lasair"]["asked"] == 3


def test_limit_asks_one_classified_and_one_unclassified_and_next_moves_by_one(tmp_path):
    rows = [row("c0", 9, "SN Ia"), row("c1", 10, "SN Ia")]
    rows += [row(f"u{k}", 20 + k, discovered=f"2026-11-{30 - k} 00:00:00.000") for k in range(3)]
    header, asked = run(tmp_path, rows, limit=1)
    assert [ra for ra, _ in asked["fink"]] == [ra for ra, _ in asked["alerce"]] == [9.0, 20.0]
    assert (len(asked["antares"]), asked["lasair"]) == (2, ["query/"] * 2)
    assert {b: header["brokers"][b]["next"] for b in BROKERS} == dict.fromkeys(BROKERS, "u1")


def test_lasair_budget_and_raising_fetch_stop_only_their_broker(tmp_path):
    def refused(query, limit):
        raise ConnectionError("refused")

    rows = [row(f"c{i}", 10 + i, "SN Ia") for i in range(101)]
    header, _ = run(tmp_path, rows, antares=refused)
    brokers = header["brokers"]
    assert brokers["lasair"] == {"asked": 100, "found": 100, "calls": 100, "stop": "100 calls an hour spent", "next": None, "cycle_days": None}
    assert brokers["antares"] == {"asked": 0, "found": 0, "calls": 1, "stop": "ConnectionError: refused", "next": None, "cycle_days": None}
    assert (brokers["fink"]["asked"], brokers["fink"]["stop"], brokers["alerce"]["asked"]) == (101, None, 101)
    assert gzip.decompress((tmp_path / "2026-12-04.jsonl.gz").read_bytes())


def test_fink_integer_template_version_is_written(tmp_path):
    def fink(field, config):
        return [{**FINK, "r:ra": field["ra"], "r:dec": field["dec"], "r:templateVersion": 0}]

    run(tmp_path, [row("a", 10, "SN Ia")], fink=fink)
    lines = gzip.decompress((tmp_path / "2026-12-04.jsonl.gz").read_bytes()).decode().splitlines()
    [got] = [r for r in map(json.loads, lines) if r["source"] == "fink"]
    assert got["template_version"] == 0


def test_pittgoogle_asked_with_found_ids_only_and_keeps_via(tmp_path, monkeypatch):
    seen = []
    real = merge.merge
    monkeypatch.setattr(merge, "merge", lambda records: real(seen.extend(records) or records))
    calls = []
    run(tmp_path, [row("a", 10, "SN Ia")], pitt_calls=calls)
    ids = [FINK["r:diaObjectId"], ALERCE[0]["oid"]]
    assert calls == [(pittgoogle.SUPERNNOVA, ids), (pittgoogle.UPSILON, ids)]
    [picked] = [r for r in seen if r["source"] == "pittgoogle"]
    assert (picked["id"], picked["via"]) == (str(ids[0]), "tns")


def test_nothing_found_asks_pittgoogle_nothing(tmp_path):
    calls = []
    def empty(field, config):
        return []

    header, _ = run(tmp_path, [row("a", 10, "SN Ia")], pitt_calls=calls, fink=empty, alerce=empty, lasair=lambda *args: [])
    assert calls == []
    assert header["brokers"]["pittgoogle"] == {"asked": 0, "found": 0, "calls": 0, "stop": None}


def test_header_fields_and_cycle(tmp_path):
    header, _ = run(tmp_path, [row("a", 10, "SN Ia"), row("u0", 20), row("u1", 21), row("z", 30, reporting="ZTF")])
    entry = {"asked": 3, "found": 3, "calls": 3, "stop": None, "next": None, "cycle_days": 1}
    assert header == {
        "date": "2026-12-04",
        "classified": 1,
        "unclassified": 2,
        "brokers": {
            "fink": entry,
            "alerce": entry,
            "antares": {**entry, "found": 0},
            "lasair": entry,
            "pittgoogle": {"asked": 2, "found": 1, "calls": 2, "stop": None},
        },
    }


def test_tns_none_writes_nothing(tmp_path, monkeypatch):
    names = []
    monkeypatch.setattr(tns, "fetch", lambda name: names.append(name))
    monkeypatch.chdir(tmp_path)
    truthfirst.main()
    assert names == ["tns_public_objects.csv.zip"]
    assert not (tmp_path / "data").exists()
