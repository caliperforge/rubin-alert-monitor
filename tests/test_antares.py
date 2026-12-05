import json
from pathlib import Path

import pytest

from alert_monitor import ingest, record
from alert_monitor.sources import antares, lasair

ROOT = Path(__file__).parents[1]
LOCI = json.loads((ROOT / "tests" / "fixtures" / "antares_loci.json").read_text())
CONFIG = ingest.load_config()
FIELD0 = {**CONFIG, "fields": CONFIG["fields"][:1]}
AT = "2026-11-07T06:00:00Z"


def replay(calls):
    def fetch(query, limit):
        calls.append((query, limit))
        return LOCI

    return fetch


def test_replay_builds_valid_far_records(valid):
    got = list(antares.records(FIELD0, AT, fetch=replay([])))
    for r, locus in zip(got, LOCI, strict=True):
        p = locus["properties"]
        assert r["id"] == str(p["survey"]["lsst"]["dia_object_id"][0])
        assert (r["source"], r["labels"][0]["broker"]) == ("antares", "antares")
        assert (r["t_first"], r["t_last"]) == (record.iso(p["oldest_alert_observation_time"]), record.iso(p["newest_alert_observation_time"]))
        assert r["n_obs"] == p["num_alerts"]
        assert r["latest"] == {
            "mag": p["newest_alert_magnitude"], "band": None, "mjd": p["newest_alert_observation_time"], "flux_njy": None,
            "broker": "antares",
        }
        valid(r)


@pytest.mark.parametrize(("tag", "label"), [("dimmers", "variable"), ("matheson_extreme_vpdf", "variable"), ("high_snr", "unknown")])
def test_mapped_tag_is_label_raw_keeps_tags(tag, label):
    locus = next(locus for locus in LOCI if tag in locus["tags"])
    got = record.from_antares(locus, AT)["labels"][0]
    assert got["label"] == label
    assert json.loads(got["raw"]) == {"tags": locus["tags"], "anomaly_type": locus["properties"].get("anomaly_type")}


def test_newest_alert_carries_v11_2_fields(valid):
    got = record.from_antares(next(locus for locus in LOCI if locus["locus_id"] == "ANT2026hokgddwwj7ce"), AT)
    assert {k: got[k] for k in record.ANTARES_KEYS.values()} == {
        "template_instrument": "DECam", "mixed_instruments": False, "template_version": "v1", "reliability": 0.93,
    }
    valid(got)


def test_locus_without_alerts_has_no_v11_2_fields(valid):
    got = record.from_antares(next(locus for locus in LOCI if "alerts" not in locus), AT)
    assert got.keys().isdisjoint(record.ANTARES_KEYS.values())
    valid(got)


@pytest.mark.parametrize(
    ("window", "since"),
    [({}, lasair.mjd(AT) - 7), ({"last_run": None}, lasair.mjd(AT) - 7), ({"last_run": 61340.5}, 61340.5)],
)
def test_one_search_per_field(window, since):
    calls = []
    list(antares.records({**CONFIG, **window}, AT, fetch=replay(calls)))
    assert len(calls) == len(CONFIG["fields"])
    assert calls[0] == (
        {"query": {"bool": {"filter": [
            {"sky_distance": {"radius": "1.0 degree", "location": "10h00m25.992s +02d14m00.96s"}},
            {"range": {"properties.newest_alert_observation_time": {"gte": since}}},
            {"exists": {"field": "properties.survey.lsst.dia_object_id"}},
        ]}}},
        100,
    )


def test_empty_field_yields_nothing():
    assert list(antares.records(FIELD0, AT, fetch=lambda query, limit: [])) == []


def test_cone_gives_tns_far_records(valid):
    calls = []
    got = list(antares.cone(58.9, -49.32, 2, AT, fetch=replay(calls)))
    assert calls == [(antares.query(58.9, -49.32, 2 / 3600, 0), CONFIG["n"])]
    assert len(got) == len(LOCI)
    for r in got:
        assert r["via"] == "tns"
        valid(r)


def test_cone_empty_answer_gives_nothing():
    assert list(antares.cone(58.9, -49.32, 2, AT, fetch=lambda query, limit: [])) == []


def test_fetch_error_propagates():
    def fetch(query, limit):
        raise ConnectionError("refused")

    with pytest.raises(ConnectionError, match="refused"):
        list(antares.records(FIELD0, AT, fetch=fetch))
