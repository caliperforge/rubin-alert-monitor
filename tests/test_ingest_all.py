import gzip
import json
import threading
from collections import Counter
from contextlib import nullcontext
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError

import pytest
from astropy.time import Time
from jsonschema import ValidationError

from alert_monitor import ingest, ingest_all, labels, merge, views
from alert_monitor.sources import alerce, antares, fink, lasair, pittgoogle

ROOT = Path(__file__).parents[1]
CONESEARCH = json.loads((ROOT / "tests" / "fixtures" / "conesearch.json").read_text())
ALERCE = json.loads((ROOT / "tests" / "fixtures" / "alerce_field.json").read_text())
LOCI = json.loads((ROOT / "tests" / "fixtures" / "antares_loci.json").read_text())
CONFIG = ingest.load_config()
FIELDS = CONFIG["fields"]
AT = "2026-11-07T06:00:00Z"
FINK = {
    f"{f['ra']},{f['dec']}": [{**r, "r:ra": f["ra"], "r:dec": f["dec"]} for r in CONESEARCH[f"{f['ra']},{f['dec']}"]]
    for f in FIELDS
}


def fink_replay(field, config):
    return FINK[f"{field['ra']},{field['dec']}"]


def alerce_replay(field, config):
    return ALERCE if field == FIELDS[0] else []


def timeout(field, config):
    raise TimeoutError("timed out")


def unauthorized(field, config):
    raise HTTPError("https://example.invalid", 401, "Unauthorized", None, None)  # pyright: ignore[reportArgumentType]


class APIError(Exception):
    pass


def bad_gateway(field, config):
    raise APIError({"Error code": 502, "Message": "Unknown API error.", "Data": "Unknown API error."})


def days_behind(newest):
    return (datetime.fromisoformat(AT) - datetime.fromisoformat(newest)).days


def sources(fink_fetch=fink_replay, alerce_fetch=alerce_replay):
    return {"fink": (fink.records, fink_fetch), "alerce": (alerce.records, alerce_fetch)}


def header(out):
    return json.loads((out / "2026-11-07.header.json").read_text())


def records():
    return list(fink.records(CONFIG, AT, fetch=fink_replay))


def write_day(out, day, brokers, rows=()):
    out.mkdir(exist_ok=True)
    (out / f"{day}.header.json").write_text(json.dumps({"date": day, "brokers": brokers}))
    (out / f"{day}.jsonl.gz").write_bytes(gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode()))


def test_fink_records_validate(valid):
    got = list(fink.records(CONFIG, AT, fetch=fink_replay))
    ids = dict.fromkeys(str(r["r:diaObjectId"]) for f in FIELDS for r in fink_replay(f, CONFIG))
    assert [r["id"] for r in got] == list(ids)
    for r in got:
        valid(r)


def test_failing_broker_recorded_other_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest_all, "monotonic", lambda: 0.0)
    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, sources(alerce_fetch=timeout))
    lines = gzip.decompress((out / "2026-11-07.jsonl.gz").read_bytes()).decode().splitlines()
    assert [json.loads(line) for line in lines] == merge.merge(list(fink.records(CONFIG, AT, fetch=fink_replay)))
    assert header(out)["brokers"]["alerce"] == {
        "rows": 0,
        "errors": [f"TimeoutError: timed out (field {f['ra']},{f['dec']})" for f in FIELDS],
        "calls": len(FIELDS),
        "minutes": 0.0,
        "unmapped": {},
        "pages": {f"{f['ra']},{f['dec']}": 1 for f in FIELDS},
        "truncated": False,
        "lastmjd": {f"{f['ra']},{f['dec']}": None for f in FIELDS},
        "newest": None,
        "new_ids": 0,
        "stale": False,
        "behind_days": None,
        "behind": False,
        "status": "error",
    }


def test_antares_entry_in_header_and_tile_in_view(tmp_path):
    calls = []

    def first_field(query, limit):
        calls.append(query)
        return LOCI if len(calls) == 1 else []

    out = tmp_path / "objects"
    sanity = tmp_path / "label_sanity.jsonl"
    sanity.write_text("")
    ingest_all.run(CONFIG, AT, out, {**sources(), "antares": (antares.records, first_field)})
    entry = header(out)["brokers"]["antares"]
    assert (entry["rows"], entry["errors"], entry["calls"], entry["status"]) == (len(LOCI), [], len(FIELDS), "ok")
    assert views.build(out, sanity)["tiles"]["antares"] == views.tile(entry)
    assert list(ingest_all.SOURCES) == ["fink", "alerce", "lasair", "antares", "pittgoogle"]


def test_pittgoogle_entry_in_header_and_tile_in_view(tmp_path):
    calls = []

    def one_ia(sql, ids, since):
        calls.append(ids)
        return [{"diaObjectId": ids[-1], "predicted_class": 0, "prob_class0": 0.9, "prob_class1": 0.1}] if sql == pittgoogle.SUPERNNOVA else []

    out = tmp_path / "objects"
    sanity = tmp_path / "label_sanity.jsonl"
    sanity.write_text("")
    ingest_all.run(CONFIG, AT, out, {**sources(), "pittgoogle": (pittgoogle.records, one_ia)})
    ids = [int(i) for i in dict.fromkeys(r["id"] for r in records() + list(alerce.records(CONFIG, AT, fetch=alerce_replay))) if i.isdigit()]
    assert calls == [ids, ids]
    entry = header(out)["brokers"]["pittgoogle"]
    assert (entry["rows"], entry["errors"], entry["calls"]) == (1, [], 2)
    assert views.build(out, sanity)["tiles"]["pittgoogle"] == views.tile(entry)
    merged = [json.loads(line) for line in gzip.decompress((out / "2026-11-07.jsonl.gz").read_bytes()).decode().splitlines()]
    [hit] = [r for r in merged if r["id"] == str(ids[-1])]
    assert "pittgoogle" in {label["broker"] for label in hit["labels"]}


def test_failing_antares_recorded_others_write(tmp_path):
    def refused(query, limit):
        raise ConnectionError("refused")

    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, {**sources(), "antares": (antares.records, refused)})
    lines = gzip.decompress((out / "2026-11-07.jsonl.gz").read_bytes()).decode().splitlines()
    assert [json.loads(line) for line in lines] == merge.merge(records() + list(alerce.records(CONFIG, AT, fetch=alerce_replay)))
    entry = header(out)["brokers"]["antares"]
    assert (entry["errors"], entry["status"]) == (["ConnectionError: refused"], "error")


def test_pittgoogle_over_cap_recorded_others_write(tmp_path):
    def over_cap(sql, ids, since):
        raise ValueError("dry run would scan 2000000000 bytes, over the cap of 1000000000")

    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, {**sources(), "pittgoogle": (pittgoogle.records, over_cap)})
    lines = gzip.decompress((out / "2026-11-07.jsonl.gz").read_bytes()).decode().splitlines()
    assert [json.loads(line) for line in lines] == merge.merge(records() + list(alerce.records(CONFIG, AT, fetch=alerce_replay)))
    entry = header(out)["brokers"]["pittgoogle"]
    assert (entry["errors"], entry["status"]) == (["ValueError: dry run would scan 2000000000 bytes, over the cap of 1000000000"], "error")


def test_all_brokers_failing_raises_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("ALERT_MONITOR_SMOKE", raising=False)
    out = tmp_path / "objects"
    write_day(out, "2026-11-06", {"fink": {"status": "error"}, "alerce": {"status": "error"}})
    with pytest.raises(RuntimeError, match=r"'fink': \['TimeoutError: timed out'.*'alerce': \['TimeoutError: timed out \(field 150\.1083,2\.2336\)', .*'TimeoutError: timed out \(field 320\.0,15\.0\)'\]"):
        ingest_all.run(CONFIG, AT, out, sources(timeout, timeout))
    assert not (out / "2026-11-07.header.json").exists()
    assert not (out / "2026-11-07.jsonl.gz").exists()


def test_capped_broker_keeps_rows_and_later_brokers_run(tmp_path, monkeypatch):
    now, calls, starts = [0.0], [], []

    def slow_alerce(field, config):
        calls.append(field)
        starts.append(config["lastmjd"][0])
        now[0] += 61
        return alerce_replay(field, config)

    def slow_lasair(endpoint, params, token):
        calls.append(endpoint)
        now[0] += 61
        return []

    monkeypatch.setattr(ingest_all, "monotonic", lambda: now[0])
    monkeypatch.setenv("LASAIR_LSST_TOKEN", "token")
    out = tmp_path / "objects"
    write_day(out, "2026-11-06", {"alerce": {"lastmjd": {"150.1083,2.2336": 61000.0}}})
    config = {**CONFIG, "caps": {"alerce": 1, "lasair": 1, "fink": 1}}
    srcs = {"alerce": (alerce.records, slow_alerce), "lasair": (lasair.records, slow_lasair), "fink": (fink.records, fink_replay)}
    ingest_all.run(config, AT, out, srcs)
    brokers = header(out)["brokers"]
    a, la, f = brokers["alerce"], brokers["lasair"], brokers["fink"]
    assert calls == [FIELDS[0], "query/"]
    assert (a["rows"], a["calls"], a["errors"]) == (len(ALERCE), 1, ["stopped at cap after 1 calls, 1.0 min"])
    assert a["lastmjd"] == {**{f"{f['ra']},{f['dec']}": None for f in FIELDS}, "150.1083,2.2336": max(r["lastmjd"] for r in ALERCE)}
    assert "gap" not in a
    assert (la["calls"], la["errors"], la["last_run"]) == (1, ["stopped at cap after 1 calls, 1.0 min"], None)
    assert (f["rows"], f["calls"], f["errors"]) == (len(records()), len(FIELDS), [])
    assert (out / "2026-11-07.jsonl.gz").exists()
    ingest_all.run(config, "2026-11-08T06:00:00Z", out, {"alerce": (alerce.records, slow_alerce)})
    assert starts == [61000.0, max(r["lastmjd"] for r in ALERCE)]


def test_broker_start_and_end_logged_to_stderr(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ingest_all, "monotonic", lambda: 0.0)
    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, sources())
    brokers = header(out)["brokers"]
    assert capsys.readouterr().err == (
        f"fink start\nfink end: {len(FIELDS)} calls, {brokers['fink']['rows']} rows, 0.0 min\n"
        f"alerce start\nalerce end: {len(FIELDS)} calls, {brokers['alerce']['rows']} rows, 0.0 min\n"
    )


def test_header_per_broker(tmp_path, monkeypatch):
    monkeypatch.setattr(ingest_all, "monotonic", lambda: 0.0)
    calls = []

    def flaky(field, config):
        calls.append(field)
        if len(calls) == 1:
            raise TimeoutError("timed out")
        return fink_replay(field, config)

    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, sources(fink_fetch=flaky))
    fink_rows = ingest.snapshot(date(2026, 11, 7), CONFIG, fink_replay)["rows"]
    fink_raw = Counter(str(r["f:main_label_classifier"]) for r in fink_rows)
    alerce_raw = Counter(r["class_name"] for r in ALERCE)
    fink_got, alerce_got = records(), list(alerce.records(CONFIG, AT, fetch=alerce_replay))
    assert header(out) == {
        "date": "2026-11-07",
        "brokers": {
            "fink": {
                "rows": len(fink_rows),
                "errors": ["TimeoutError: timed out"],
                "calls": len(FIELDS) + 1,
                "minutes": 0.0,
                "unmapped": {k: n for k, n in fink_raw.items() if k not in labels.TABLE["fink"]},
                "newest": max(r["t_last"] for r in fink_got),
                "new_ids": len({r["id"] for r in fink_got}),
                "stale": False,
                "behind_days": days_behind(max(r["t_last"] for r in fink_got)),
                "behind": True,
                "status": "ok",
            },
            "alerce": {
                "rows": len(ALERCE),
                "errors": [],
                "calls": len(FIELDS),
                "minutes": 0.0,
                "unmapped": {k: n for k, n in alerce_raw.items() if k not in labels.TABLE["alerce"]},
                "pages": {f"{f['ra']},{f['dec']}": 1 for f in FIELDS},
                "truncated": False,
                "lastmjd": {
                    f"{f['ra']},{f['dec']}": max(r["lastmjd"] for r in ALERCE) if f == FIELDS[0] else None for f in FIELDS
                },
                "newest": max(r["t_last"] for r in alerce_got),
                "new_ids": len({r["id"] for r in alerce_got}),
                "stale": False,
                "behind_days": days_behind(max(r["t_last"] for r in alerce_got)),
                "behind": True,
                "status": "ok",
            },
        },
    }


def test_alerce_cap_marks_truncated(tmp_path):
    def full(field, config):
        return [{**ALERCE[0], "oid": f"cap{i}"} for i in range(50)] if field == FIELDS[0] else []

    out = tmp_path / "objects"
    ingest_all.run({**CONFIG, "n": 1}, AT, out, sources(alerce_fetch=full))
    entry = header(out)["brokers"]["alerce"]
    assert entry["pages"]["150.1083,2.2336"] == 50
    assert entry["truncated"] is True
    assert entry["errors"] == ["Truncated: 150.1083,2.2336 filled 50 pages"]
    assert entry["status"] == "ok"


def test_backfill_full_cone_adds_no_truncation_error(tmp_path):
    def full(field, config):
        return [{**ALERCE[0], "oid": f"cap{i}"} for i in range(50)] if field == FIELDS[0] else []

    out = tmp_path / "objects"
    ingest_all.run({**CONFIG, "n": 1}, AT, out, sources(alerce_fetch=full), backfill=True)
    assert header(out)["brokers"]["alerce"]["errors"] == []


def previous_headers(out):
    for day, mjd in [("2026-11-05", 61349.0), ("2026-11-06", 61350.0), ("2026-11-07", 61351.0)]:
        write_day(out, day, {"alerce": {"lastmjd": {"150.1083,2.2336": mjd, "58.9,-49.32": mjd + 10}}})


def test_same_newest_is_stale_with_no_new_ids(tmp_path):
    out = tmp_path / "objects"
    write_day(out, "2026-11-06", {"fink": {"newest": max(r["t_last"] for r in records())}}, records())
    ingest_all.run(CONFIG, AT, out, sources())
    entry = header(out)["brokers"]["fink"]
    assert (entry["stale"], entry["new_ids"]) == (True, 0)


@pytest.mark.parametrize("before", [{"fink": {"newest": "2000-01-01T00:00:00.000Z"}}, {"fink": {}}, None])
def test_moved_newest_counts_new_ids(tmp_path, before):
    ids = list(dict.fromkeys(r["id"] for r in records()))
    out = tmp_path / "objects"
    if before is not None:
        write_day(out, "2026-11-06", before, [r for r in records() if r["id"] not in ids[:3]])
    ingest_all.run(CONFIG, AT, out, sources())
    entry = header(out)["brokers"]["fink"]
    assert (entry["stale"], entry["new_ids"]) == (False, len(ids) if before is None else 3)


def stale_days(out, stale):
    newest = max(r["t_last"] for r in records())
    for day, s in zip(["2026-11-05", "2026-11-06"], stale, strict=True):
        write_day(out, day, {"fink": {"newest": newest, "stale": s}})


def test_stale_three_days_named_in_summary(tmp_path, capsys):
    out = tmp_path / "objects"
    stale_days(out, [True, True])
    ingest_all.run(CONFIG, AT, out, sources())
    brokers = header(out)["brokers"]
    f, a = brokers["fink"], brokers["alerce"]
    assert capsys.readouterr().out == (
        f"2026-11-07: fink {f['new_ids']} new, alerce {a['new_ids']} new; stale 3 days: fink"
        f"; behind: fink {f['behind_days']} d, alerce {a['behind_days']} d\n"
    )


@pytest.mark.parametrize(("ago", "days", "part"), [(328.5, 328, "; behind: alerce 328 d"), (1.5, 1, "")])
def test_behind_over_three_days_named_in_summary(tmp_path, capsys, ago, days, part):
    last = Time(AT[:19], format="isot", scale="utc").tai.mjd - ago  # pyright: ignore[reportAttributeAccessIssue]
    rows = [{**r, "firstmjd": last, "lastmjd": last} for r in ALERCE]
    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, {"alerce": (alerce.records, lambda field, config: rows if field == FIELDS[0] else [])})
    entry = header(out)["brokers"]["alerce"]
    assert (entry["behind_days"], entry["behind"]) == (days, days > 3)
    assert capsys.readouterr().out == f"2026-11-07: alerce {entry['new_ids']} new{part}\n"


@pytest.mark.parametrize(
    ("alerce_fetch", "why"),
    [(unauthorized, "401"), (timeout, "TimeoutError"), (bad_gateway, "APIError 502: Unknown API error.")],
)
def test_errors_without_rows_named_failing(tmp_path, capsys, alerce_fetch, why):
    calls = []

    def flaky(field, config):
        calls.append(field)
        if len(calls) == 1:
            raise TimeoutError("timed out")
        return fink_replay(field, config)

    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, sources(fink_fetch=flaky, alerce_fetch=alerce_fetch))
    f = header(out)["brokers"]["fink"]
    assert f["errors"] == ["TimeoutError: timed out"]
    assert capsys.readouterr().out == (
        f"2026-11-07: fink {f['new_ids']} new, alerce 0 new; behind: fink {f['behind_days']} d; failing: alerce ({why})\n"
    )


@pytest.mark.parametrize(
    ("before", "smoke", "exits"),
    [
        (None, None, False),
        ({"alerce": {"status": "error"}}, None, True),
        ({"fink": {"status": "error"}}, None, False),
        ({"alerce": {"status": "suspect"}}, None, False),
        ({"alerce": {"status": "error"}}, "1", False),
    ],
)
def test_broker_failure_fails_the_run_only_outside_smoke(tmp_path, capsys, monkeypatch, before, smoke, exits):
    def no_rows(field, config):
        raise lasair.NoRows("every field query returned no rows")

    if smoke:
        monkeypatch.setenv("ALERT_MONITOR_SMOKE", smoke)
    else:
        monkeypatch.delenv("ALERT_MONITOR_SMOKE", raising=False)
    out = tmp_path / "objects"
    if before is not None:
        write_day(out, "2026-11-06", before)
    with pytest.raises(SystemExit, match="^1$") if exits else nullcontext():
        assert ingest_all.run(CONFIG, AT, out, sources(alerce_fetch=no_rows)) == out / "2026-11-07.jsonl.gz"
    assert header(out)["brokers"]["alerce"]["status"] == "error"
    assert capsys.readouterr().out.endswith("failing: alerce (NoRows)\n")


def test_hanging_alerce_call_times_out_named_failing(tmp_path, capsys, monkeypatch):
    release = threading.Event()

    class Client:
        def query_objects(self, **kwargs):
            release.wait()

    monkeypatch.setattr(alerce, "Alerce", Client)
    monkeypatch.setattr(alerce, "TIMEOUT", 0.05)
    monkeypatch.setattr(alerce, "sleep", lambda wait: None)
    out = tmp_path / "objects"
    ingest_all.run(CONFIG, AT, out, sources(alerce_fetch=alerce.fetch_field))
    brokers = header(out)["brokers"]
    assert brokers["alerce"]["errors"][0].startswith("TimeoutError")
    assert brokers["fink"]["rows"]
    assert capsys.readouterr().out.endswith("failing: alerce (TimeoutError)\n")
    release.set()


@pytest.mark.parametrize(("stale", "alerce_fetch"), [([False, True], alerce_replay), ([True, True], timeout)])
def test_stale_two_days_or_nothing_moved_not_named(tmp_path, capsys, stale, alerce_fetch):
    out = tmp_path / "objects"
    stale_days(out, stale)
    ingest_all.run(CONFIG, AT, out, sources(alerce_fetch=alerce_fetch))
    assert header(out)["brokers"]["fink"]["stale"] is True
    assert "stale 3 days" not in capsys.readouterr().out


def test_no_broker_new_is_quiet(tmp_path):
    out = tmp_path / "objects"
    write_day(out, "2026-11-06", {}, records() + list(alerce.records(CONFIG, AT, fetch=alerce_replay)))
    assert ingest_all.run(CONFIG, AT, out, sources()) == out / "2026-11-07.jsonl.gz"
    assert {b: e["status"] for b, e in header(out)["brokers"].items()} == {"fink": "quiet", "alerce": "quiet"}


def test_zero_new_while_another_moves_is_suspect_and_red_the_second_day(tmp_path):
    out = tmp_path / "objects"
    write_day(out, "2026-11-06", {}, records())
    ingest_all.run(CONFIG, AT, out, sources())
    assert {b: e["status"] for b, e in header(out)["brokers"].items()} == {"fink": "suspect", "alerce": "ok"}
    write_day(out, "2026-11-06", {"fink": {"status": "suspect"}}, records())
    with pytest.raises(SystemExit, match="^1$"):
        ingest_all.run(CONFIG, AT, out, sources())


def test_since_read_from_previous_day_header(tmp_path):
    configs = []

    def fetch(field, config):
        configs.append(config)
        return alerce_replay(field, config)

    out = tmp_path / "objects"
    previous_headers(out)
    ingest_all.run(CONFIG, AT, out, sources(alerce_fetch=fetch))
    assert [c.get("lastmjd", [None])[0] for c in configs] == [61350.0, 61360.0, *[None] * 6]
    assert header(out)["brokers"]["alerce"]["lastmjd"] == {
        "150.1083,2.2336": max(61350.0, *(r["lastmjd"] for r in ALERCE)),
        "58.9,-49.32": 61360.0,
        "9.45,-44.025": None,
        "52.9792,-28.1167": None,
        "63.6,-47.6": None,
        "35.575,-4.8167": None,
        "187.4446,8.0006": None,
        "320.0,15.0": None,
    }


def test_backfill_ignores_previous_header(tmp_path):
    configs = []

    def fetch(field, config):
        configs.append(config)
        return alerce_replay(field, config)

    out = tmp_path / "objects"
    previous_headers(out)
    ingest_all.run(CONFIG, AT, out, sources(alerce_fetch=fetch), backfill=True)
    assert {(c["since"], c["backfill"]) for c in configs} == {(None, True)}
    assert all("lastmjd" not in c for c in configs)


def test_capped_run_records_gap_in_header(tmp_path):
    def full(field, config):
        return [{**ALERCE[0], "oid": f"cap{i}", "lastmjd": 61351.0 + i / 100} for i in range(400)] if field == FIELDS[0] else []

    out = tmp_path / "objects"
    previous_headers(out)
    ingest_all.run({**CONFIG, "n": 1}, AT, out, sources(alerce_fetch=full))
    entry = header(out)["brokers"]["alerce"]
    assert entry["gap"] == {"150.1083,2.2336": [61350.0, 61351.0]}
    assert entry["lastmjd"]["150.1083,2.2336"] == 61350.0
    assert entry["errors"] == ["Truncated: 150.1083,2.2336 filled 400 pages"]


def test_backfill_reads_previous_header_gap(tmp_path):
    calls = []

    def fetch(field, config):
        calls.append((field, config))
        return ALERCE

    out = tmp_path / "objects"
    write_day(out, "2026-11-06", {"alerce": {"lastmjd": {"150.1083,2.2336": 61350.0}, "gap": {"61.96,-48.71": [61340.0, 61345.0]}}})
    ingest_all.run(CONFIG, AT, out, {"alerce": (alerce.records, fetch)}, backfill=True)
    [(field, config)] = calls
    assert field == {"ra": 61.96, "dec": -48.71}
    assert config["lastmjd"] == [61340.0, 61345.0]
    assert field not in FIELDS
    entry = header(out)["brokers"]["alerce"]
    assert (entry["pages"], entry["lastmjd"]) == ({"61.96,-48.71": 1}, {"61.96,-48.71": max(r["lastmjd"] for r in ALERCE)})
    assert "gap" not in entry


def test_records_error_after_rows_moves_no_lastmjd(tmp_path):
    def broken(config, at, fetch):
        yield from alerce.records(config, at, fetch=fetch)
        raise ValueError("bad row")

    out = tmp_path / "objects"
    write_day(out, "2026-11-06", {"alerce": {"lastmjd": {"150.1083,2.2336": 61000.0}}})
    ingest_all.run(CONFIG, AT, out, {"fink": (fink.records, fink_replay), "alerce": (broken, alerce_replay)})
    entry = header(out)["brokers"]["alerce"]
    assert (entry["rows"], entry["errors"]) == (0, ["ValueError: bad row"])
    assert entry["lastmjd"] == {**{f"{f['ra']},{f['dec']}": None for f in FIELDS}, "150.1083,2.2336": 61000.0}


def test_invalid_record_dropped_and_counted(tmp_path, valid):
    def bad(field, config):
        rows = fink_replay(field, config)
        return [{**rows[0], "r:ra": 400}, *rows[1:]] if field == FIELDS[0] else rows

    path = ingest_all.run(CONFIG, AT, tmp_path / "objects", sources(fink_fetch=bad))
    got = [json.loads(line) for line in gzip.decompress(path.read_bytes()).decode().splitlines()]
    merged = merge.merge(list(fink.records(CONFIG, AT, fetch=bad)) + list(alerce.records(CONFIG, AT, fetch=alerce_replay)))
    [dropped] = [r for r in merged if r["ra"] == 400]
    assert got == [r for r in merged if r is not dropped]
    with pytest.raises(ValidationError) as exc:
        valid(dropped)
    entry = header(tmp_path / "objects")["brokers"]["fink"]
    assert (entry["invalid"], entry["invalid_error"]) == (1, exc.value.message)


def test_nan_in_broker_row_lands_as_null(tmp_path, valid):
    def nan(field, config):
        rows = fink_replay(field, config)
        if field != FIELDS[0]:
            return rows
        return [{**rows[0], "r:mixedInstruments": float("nan")}, {**rows[1], "r:mixedInstruments": "nan"}, *rows[2:]]

    path = ingest_all.run(CONFIG, AT, tmp_path / "objects", sources(fink_fetch=nan))
    lines = gzip.decompress(path.read_bytes()).decode().splitlines()
    assert path == tmp_path / "objects" / "2026-11-07.jsonl.gz"
    assert not any("NaN" in line for line in lines)
    got = {r["id"]: r for r in map(json.loads, lines)}
    for r in got.values():
        valid(r)
    for row in fink_replay(FIELDS[0], CONFIG)[:2]:
        assert got[str(row["r:diaObjectId"])]["mixed_instruments"] is None
    assert "invalid" not in header(tmp_path / "objects")["brokers"]["fink"]


def test_written_lines_validate(tmp_path, valid):
    path = ingest_all.run(CONFIG, AT, tmp_path / "objects", sources())
    assert path == tmp_path / "objects" / "2026-11-07.jsonl.gz"
    got = [json.loads(line) for line in gzip.decompress(path.read_bytes()).decode().splitlines()]
    for r in got:
        valid(r)
    fink_got = list(fink.records(CONFIG, AT, fetch=fink_replay))
    assert got == merge.merge(fink_got + list(alerce.records(CONFIG, AT, fetch=alerce_replay)))
