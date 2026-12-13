import json
from itertools import pairwise
from pathlib import Path

import pytest

from alert_monitor import ingest
from alert_monitor.sources import lasair
from scripts import probe_lasair

QUERY = json.loads((Path(__file__).parents[1] / "tests" / "fixtures" / "lasair_query.json").read_text())
CONFIG = ingest.load_config()
DAYS = [f"2026-12-{d:02d}" for d in range(6, 14)]


def replay(calls):
    def fetch(endpoint, params, token):
        calls.append((endpoint, params, token))
        return QUERY

    return fetch


def test_one_boxed_query_per_day(monkeypatch, capsys):
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "test-token")
    daily, calls = [], []
    list(lasair.records(CONFIG, "2026-12-13T06:00:00Z", fetch=replay(daily)))
    probe_lasair.main("2026-12-13", fetch=replay(calls))
    boxes = " OR ".join(f"({q['conditions'].split(' AND lastDiaSourceMjdTai')[0]})" for _, q, _ in daily)
    assert calls == [
        (
            "query/",
            {
                **daily[0][1],
                "conditions": f"({boxes}) AND lastDiaSourceMjdTai > {lasair.mjd(lo + 'T00:00:00Z')}"
                f" AND lastDiaSourceMjdTai <= {lasair.mjd(hi + 'T00:00:00Z')}",
            },
            "test-token",
        )
        for lo, hi in pairwise(DAYS)
    ]
    newest = max(row["lastDiaSourceMjdTai"] for row in QUERY)
    assert capsys.readouterr().out.splitlines() == [f"{day} {len(QUERY)} {newest}" for day in DAYS[:7]]


def test_empty_day_prints_dash(monkeypatch, capsys):
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "test-token")
    probe_lasair.main("2026-12-13", fetch=lambda *args: [])
    assert capsys.readouterr().out.splitlines() == [f"{day} 0 -" for day in DAYS[:7]]


def test_non_list_answer_raises_not_zero(monkeypatch, capsys):
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "test-token")
    with pytest.raises(TypeError, match="expected a JSON list, got {}"):
        probe_lasair.main("2026-12-13", fetch=lambda *args: {})
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("value", [None, ""])
def test_no_token_exits_before_any_call(monkeypatch, value):
    monkeypatch.delenv("LASAIR_LSST_TOKEN", raising=False)
    if value is not None:
        monkeypatch.setenv("LASAIR_LSST_TOKEN", value)
    calls = []
    with pytest.raises(SystemExit, match="^no LASAIR_LSST_TOKEN$"):
        probe_lasair.main("2026-12-13", fetch=replay(calls))
    assert calls == []
