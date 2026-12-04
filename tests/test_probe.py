import io
from datetime import date
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

import pytest
import yaml

from alert_monitor import probe, tns

ROOT = Path(__file__).parents[1]
OBJECTS = [{"ra": 1.0, "dec": 2.0}, {"ra": 3.0, "dec": 4.0}, {"ra": 5.0, "dec": 6.0}]


def row(reporting="", source="", kind="SN Ia", discovered="2026-11-30 05:00:00.000"):
    return {"reporting_group": reporting, "source_group": source, "type": kind, "discoverydate": discovered}


def timed(durations):
    now, left = [0.0], iter(durations)

    def call(obj):
        now[0] += next(left)
        return obj

    return call, lambda: now[0]


def test_rubin_keeps_classified_2026_rubin_rows():
    kept = row(source="Rubin")
    rows = [kept, row(reporting="Rubin", kind=""), row(reporting="Rubin", discovered="2025-12-31"), row("ZTF", "ZTF")]
    assert probe.rubin(rows) == [kept]


def test_refusal_stops_one_broker_with_its_response():
    n = iter(range(1, 100))

    def refuses(obj):
        if next(n) == 5:
            raise HTTPError("https://broker", 429, "Too Many Requests", Message(), io.BytesIO(b"slow down"))
        return []

    results = probe.probe(OBJECTS, {"fink": lambda o: [], "alerce": refuses, "antares": lambda o: []}, print, 20)
    assert (results["alerce"]["answered"], results["alerce"]["refusal"]) == (4, "call 5: HTTP 429: slow down")
    assert [(results[b]["answered"], results[b]["refusal"]) for b in ("fink", "antares")] == [(20, None), (20, None)]


@pytest.mark.parametrize(("ceiling", "answered", "seconds"), [(5, 5, 2000), (3000, 9, 3600)])
def test_ceiling_or_hour_stops_and_calls_per_hour(ceiling, answered, seconds):
    call, clock = timed([400] * 20)
    got = probe.measure(call, OBJECTS, ceiling, clock)
    assert (got["answered"], got["seconds"], got["per_hour"]) == (answered, seconds, answered / seconds * 3600)
    assert got["answers"] == OBJECTS


def test_slow_call_recorded_and_loop_goes_on():
    call, clock = timed([1, 1, 1, 1, 6, 1])
    got = probe.measure(call, OBJECTS, 6, clock)
    assert (got["answered"], got["slow"], got["refusal"]) == (6, "call 5: 6.0 s", None)


@pytest.mark.parametrize(
    ("fink", "alerce", "ids"),
    [([{"r:diaObjectId": 7}, {"r:diaObjectId": 8}], [{"oid": "8"}, {"oid": "9"}], [7, 8, 9]), ([], [], [])],
)
def test_pittgoogle_one_call_per_found_id(fink, alerce, ids):
    looked = []
    calls = {"fink": lambda o: fink, "alerce": lambda o: alerce, "antares": lambda o: []}
    got = probe.probe(OBJECTS, calls, looked.append, 6)["pittgoogle"]
    assert (looked, got["answered"]) == (ids, len(ids))
    assert got["refusal"] == (None if ids else "no Rubin ids from fink or alerce")


def test_note_has_four_rows_with_limits_and_links(tmp_path):
    calls = {"fink": lambda o: [], "alerce": lambda o: [], "antares": lambda o: []}
    out = tmp_path / "broker_limits.md"
    probe.note(probe.probe(OBJECTS, calls, print, 6), date(2026, 12, 4), 3, out)
    lines = out.read_text().splitlines()
    assert lines[0] == "Broker limits on 2026-12-04, probed with 3 classified Rubin objects on TNS."
    rows = [line.split(" | ") for line in lines[4:]]
    assert [r[0] for r in rows] == ["| fink", "| alerce", "| antares", "| pittgoogle"]
    assert [r[4] for r in rows] == ["none in 6 calls"] * 3 + ["no Rubin ids from fink or alerce"]
    assert all("https://" in r[6] for r in rows)


def test_tns_failure_exits_and_writes_no_note(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "results").mkdir()
    monkeypatch.setattr(tns, "fetch", lambda name, columns: None)
    with pytest.raises(SystemExit) as exit_:
        probe.main()
    assert exit_.value.code != 0
    assert not (tmp_path / "results" / "broker_limits.md").exists()


def test_workflow_dispatch_only_gcp_env_and_key_removed_always():
    flow = yaml.safe_load((ROOT / ".github" / "workflows" / "broker-probe.yml").read_text())
    steps = flow["jobs"]["probe"]["steps"]
    named = {step.get("name") or step.get("id"): step for step in steps}
    assert flow[True] == {"workflow_dispatch": None}
    assert named["probe"]["run"] == "uv run python -m alert_monitor.probe"
    assert named["probe"]["env"] == {
        "GOOGLE_APPLICATION_CREDENTIALS": "${{ runner.temp }}/gcp-rubin-key.json",
        "GOOGLE_CLOUD_PROJECT": "caliperforge-rubin",
    }
    assert steps.index(named["gcp key"]) < steps.index(named["probe"])
    assert (steps[-1]["name"], steps[-1]["if"]) == ("remove gcp key", "always()")
