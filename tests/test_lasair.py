import gzip
import json
import ssl
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from email.message import Message
from math import cos, radians
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from alert_monitor import ingest, ingest_all
from alert_monitor.sources import alerce, lasair

ROOT = Path(__file__).parents[1]
QUERY = json.loads((ROOT / "tests" / "fixtures" / "lasair_query.json").read_text())
ALERCE = json.loads((ROOT / "tests" / "fixtures" / "alerce_field.json").read_text())
CONFIG = ingest.load_config()
FIELD0 = {**CONFIG, "fields": CONFIG["fields"][:1]}
AT = "2026-11-07T06:00:00Z"
IDS = [str(row["diaObjectId"]) for row in QUERY]
NO_ROWS = {"newest": None, "new_ids": 0, "stale": False, "behind_days": None, "behind": False, "status": "error"}
FAILED = {"last_run": None, "empty": "error"}


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "test-token")


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(ingest_all, "monotonic", lambda: 0.0)


def replay(calls):
    def fetch(endpoint, params, token):
        calls.append((endpoint, params))
        return QUERY

    return fetch


def run(tmp_path, fetch, last_run=None, exits=True, config=FIELD0):
    out = tmp_path / "objects"
    if last_run is not None:
        out.mkdir()
        (out / "2026-11-06.header.json").write_text(json.dumps({"brokers": {"lasair": {"last_run": last_run}}}))
        (out / "2026-11-06.jsonl.gz").write_bytes(gzip.compress(b""))
    sources = {"alerce": (alerce.records, lambda field, config: ALERCE), "lasair": (lasair.records, fetch)}
    with pytest.raises(SystemExit, match="^1$") if exits else nullcontext():
        ingest_all.run(config, AT, out, sources)
    return json.loads((out / "2026-11-07.header.json").read_text())["brokers"]


def test_replay_yields_sherlock_classes_in_query_order(token, valid):
    got = list(lasair.records(FIELD0, AT, fetch=replay([])))
    assert [(r["id"], r["labels"][0]["raw"]) for r in got] == [(str(row["diaObjectId"]), row["classification"]) for row in QUERY]
    assert len({r["labels"][0]["raw"] for r in got}) >= 2
    for r in got:
        valid(r)
    with pytest.raises(ValueError, match="^expected a JSON list, got dict$"):
        list(lasair.records(FIELD0, AT, fetch=lambda *args: {}))


@pytest.mark.parametrize(
    ("window", "since"),
    [({}, lasair.mjd(AT) - 7), ({"last_run": None}, lasair.mjd(AT) - 7), ({"last_run": 61340.5}, 61340.5)],
)
def test_one_joined_query_per_field(token, window, since):
    calls = []
    list(lasair.records({**CONFIG, "fields": [{"ra": 10.0, "dec": 0.0}], **window}, AT, fetch=replay(calls)))
    conditions = f"decl BETWEEN -1.0 AND 1.0 AND ra BETWEEN 9.0 AND 11.0 AND lastDiaSourceMjdTai > {since}"
    query = {"selected": lasair.SELECTED, "tables": "objects,sherlock_classifications", "conditions": conditions, "limit": 100}
    assert calls == [("query/", query)]


def test_budget_refused_before_any_call(token):
    calls = []
    assert lasair.budget(CONFIG) == 8
    with pytest.raises(ValueError, match="^budget is 90 calls, refused at 90 or more$"):
        list(lasair.records({**CONFIG, "fields": CONFIG["fields"][:1] * 90}, AT, fetch=replay(calls)))
    assert calls == []


@pytest.mark.parametrize("value", [None, ""])
def test_no_token_skips_before_any_call(monkeypatch, tmp_path, value):
    monkeypatch.delenv("LASAIR_LSST_TOKEN", raising=False)
    if value is not None:
        monkeypatch.setenv("LASAIR_LSST_TOKEN", value)
    calls = []
    with pytest.raises(lasair.Skipped, match="no token"):
        list(lasair.records(FIELD0, AT, fetch=replay(calls)))
    assert run(tmp_path, replay(calls))["lasair"] == {"rows": 0, "errors": [], "calls": 0, "minutes": 0.0, "unmapped": {}, "skipped": "no token", **NO_ROWS, **FAILED}
    assert calls == []


@pytest.mark.parametrize(
    ("raised", "entry"),
    [
        (URLError(ssl.SSLCertVerificationError()), {"rows": 0, "errors": [], "calls": 1, "minutes": 0.0, "unmapped": {}, "skipped": "host unreachable", **NO_ROWS, **FAILED}),
        (URLError("refused"), {"rows": 0, "errors": ["URLError: <urlopen error refused>"], "calls": 1, "minutes": 0.0, "unmapped": {}, **NO_ROWS, **FAILED}),
        (
            HTTPError(lasair.HOST + "query/", 401, "Unauthorized", Message(), None),
            {"rows": 0, "errors": ["HTTPError: HTTP Error 401: Unauthorized"], "calls": 1, "minutes": 0.0, "unmapped": {}, **NO_ROWS, **FAILED},
        ),
    ],
)
def test_host_failure_recorded_other_brokers_write(monkeypatch, tmp_path, token, raised, entry):
    seen = []

    def urlopen(req, timeout):
        seen.append((req.full_url, req.get_header("Authorization"), timeout))
        raise raised

    monkeypatch.setattr(lasair, "urlopen", urlopen)
    brokers = run(tmp_path, lasair.fetch)
    assert brokers["lasair"] == entry
    assert brokers["alerce"]["rows"] == len(ALERCE)
    assert seen == [("https://api.lasair.lsst.ac.uk/api/query/", "Token test-token", ingest.TIMEOUT)]


@pytest.mark.parametrize("value", ["", "test-token"])
def test_skipped_or_failed_pull_carries_last_run_forward(monkeypatch, tmp_path, value):
    def urlopen(req, timeout):
        raise URLError("refused")

    monkeypatch.setenv("LASAIR_LSST_TOKEN", value)
    monkeypatch.setattr(lasair, "urlopen", urlopen)
    entry = run(tmp_path, lasair.fetch, 61340.5)["lasair"]
    assert (entry["last_run"], entry["empty"]) == (61340.5, "error")


def test_zero_rows_recorded_as_error(tmp_path, token):
    empty = run(tmp_path / "empty", lambda *args: [])["lasair"]
    assert empty == {"rows": 0, "errors": ["NoRows: every field query returned no rows"], "calls": 1, "minutes": 0.0, "unmapped": {}, **NO_ROWS, **FAILED}
    carried = run(tmp_path, lambda *args: [], 61340.5)["lasair"]
    assert (carried["last_run"], carried["empty"]) == (61340.5, "error")
    full = run(tmp_path / "full", replay([]), exits=False)
    assert full["lasair"]["rows"] > 0
    assert "empty" not in full["lasair"]
    assert full["lasair"]["last_run"] == max(row["lastDiaSourceMjdTai"] for row in QUERY)
    assert not {"last_run", "empty"} & full["alerce"].keys()


def test_last_run_is_newest_row_across_fields(tmp_path, token):
    later = [{**row, "lastDiaSourceMjdTai": row["lastDiaSourceMjdTai"] + 0.01} for row in QUERY]
    pages = iter([later, QUERY])
    two = {**CONFIG, "fields": CONFIG["fields"][:2]}
    entry = run(tmp_path, lambda *args: next(pages), 61340.5, exits=False, config=two)["lasair"]
    assert entry["last_run"] == max(row["lastDiaSourceMjdTai"] for row in later)


def test_partial_pull_keeps_last_run(tmp_path, token):
    calls = []

    def fetch(*args):
        calls.append(args)
        if len(calls) > 1:
            raise URLError("refused")
        return QUERY

    two = {**CONFIG, "fields": CONFIG["fields"][:2]}
    entry = run(tmp_path, fetch, 61340.5, config=two)["lasair"]
    assert (len(calls), entry["last_run"]) == (2, 61340.5)


def test_window_starts_at_stored_last_run(tmp_path, token):
    calls = []
    run(tmp_path, replay(calls), 61340.5, exits=False)
    assert calls[0][1]["conditions"].endswith(" AND lastDiaSourceMjdTai > 61340.5")


def test_cone_gives_tns_far_records(token, valid):
    calls = []
    got = list(lasair.cone(58.9, -49.32, 2, AT, fetch=replay(calls)))
    r = 2 / 3600
    dra = r / cos(radians(-49.32))
    conditions = f"decl BETWEEN {-49.32 - r} AND {-49.32 + r} AND ra BETWEEN {58.9 - dra} AND {58.9 + dra}"
    query = {"selected": lasair.SELECTED, "tables": "objects,sherlock_classifications", "conditions": conditions, "limit": CONFIG["n"]}
    assert calls == [("query/", query)]
    assert [rec["id"] for rec in got] == IDS
    for rec in got:
        assert rec["via"] == "tns"
        valid(rec)


@pytest.mark.parametrize(("spent", "sent"), [(0, 100), (98, 2)])
def test_batch_stops_before_the_101st_call_an_hour(token, spent, sent):
    calls = []
    got, reason = lasair.batch([(10.0 + i, 0.0) for i in range(101)], 2, AT, fetch=replay(calls), spent=spent)
    assert [e for e, _ in calls] == ["query/"] * sent
    assert [r["id"] for r in got] == IDS * sent
    assert all(r["via"] == "tns" for r in got)
    assert reason == "100 calls an hour spent"


def test_batch_without_token_sends_nothing(monkeypatch):
    monkeypatch.delenv("LASAIR_LSST_TOKEN", raising=False)
    calls = []
    assert lasair.batch([(58.9, -49.32)], 2, AT, fetch=replay(calls)) == ([], "no token")
    assert calls == []


def test_batch_inside_budget_returns_every_record(token):
    calls = []
    got, reason = lasair.batch([(10.0, 0.0), (11.0, 0.0), (12.0, 0.0)], 2, AT, fetch=replay(calls))
    assert [r["id"] for r in got] == IDS * 3
    assert len(calls) == 3
    assert reason is None


@pytest.mark.live
def test_live_joined_query(valid):
    calls = []

    def fetch(endpoint, params, token):
        calls.append(endpoint)
        return lasair.fetch(endpoint, params, token)

    yesterday = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        got = list(lasair.records({**FIELD0, "n": 10}, yesterday, fetch=fetch))
    except lasair.Skipped as exc:
        pytest.skip(str(exc))
    assert calls == ["query/"]
    for r in got:
        valid(r)
