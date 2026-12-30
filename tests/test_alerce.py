import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from astropy.time import Time

from alert_monitor import ingest, ingest_all, labels, record
from alert_monitor.sources import alerce

ROOT = Path(__file__).parents[1]
FIXTURE = json.loads((ROOT / "tests" / "fixtures" / "alerce_field.json").read_text())
CONFIG = ingest.load_config()
FIELD0 = {**CONFIG, "fields": CONFIG["fields"][:1]}
AT = "2026-11-07T06:00:00Z"
COSMOS = {171194031222030448: -1810.9791, 170424318868062365: 1757.7882, 170028520219607167: -8173.8154}


class Stub:
    def query_detections(self, oid, format, survey):
        return []


class APIError(Exception):
    pass


def api_error(code):
    return APIError({"Error code": code, "Message": "Unknown API error.", "Data": "Unknown API error."})


def test_fixture_replays_into_valid_records(valid):
    got = list(alerce.records(FIELD0, AT, fetch=lambda field, config: FIXTURE))
    assert [r["id"] for r in got] == [str(row["oid"]) for row in FIXTURE]
    for r in got:
        valid(r)


def test_cone_gives_tns_far_records(valid):
    calls = []

    def fetch(field, config):
        calls.append((field, config))
        return FIXTURE

    got = list(alerce.cone(58.9, -49.32, 2, AT, fetch=fetch))
    ((field, config),) = calls
    assert field == {"ra": 58.9, "dec": -49.32}
    assert config["radius"] == 2 and "lastmjd" not in config
    assert [r["id"] for r in got] == [str(row["oid"]) for row in FIXTURE]
    for r in got:
        assert r["via"] == "tns"
        valid(r)


def test_cone_empty_answer_gives_nothing():
    assert list(alerce.cone(58.9, -49.32, 2, AT, fetch=lambda field, config: [])) == []


def test_every_fixture_class_is_mapped():
    assert {row["class_name"] for row in FIXTURE} <= set(labels.TABLE["alerce"])


def test_unmapped_class_is_unknown():
    row = {**FIXTURE[0], "class_name": "Periodic-Other"}
    (got,) = alerce.records(FIELD0, AT, fetch=lambda field, config: [row])
    assert got["labels"][0]["label"] == "unknown"


def test_fetch_refuses_non_list(monkeypatch):
    calls = []

    class Client:
        def query_objects(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(alerce, "Alerce", Client)
    with pytest.raises(ValueError, match="expected a JSON list, got NoneType"):
        alerce.fetch_field(CONFIG["fields"][0], CONFIG)
    assert calls == [
        {
            "survey": "lsst",
            "format": "json",
            "ra": 150.1083,
            "dec": 2.2336,
            "radius": 3600,
            "page_size": 100,
            "page": 1,
            "order_by": "lastmjd",
            "order_mode": "DESC",
        }
    ]


@pytest.mark.parametrize("error", [api_error(500), api_error(502), api_error(599), TimeoutError("timed out")])
def test_fetch_retries_transient_error_after_wait(monkeypatch, error):
    errors, sleeps = [error], []

    class Client(Stub):
        def query_objects(self, **kwargs):
            if errors:
                raise errors.pop()
            return [{"oid": 1, "lastmjd": 61400.0}]

    monkeypatch.setattr(alerce, "Alerce", Client)
    monkeypatch.setattr(alerce, "sleep", sleeps.append)
    assert alerce.fetch_field(CONFIG["fields"][0], CONFIG) == [{"oid": 1, "lastmjd": 61400.0, "newest": None}]
    assert sleeps == [30]


@pytest.mark.parametrize("error", [api_error(404), api_error(600), APIError({}), ValueError("expected a JSON list, got NoneType")])
def test_fetch_raises_other_error_without_retry(monkeypatch, error):
    calls, sleeps = [], []

    class Client:
        def query_objects(self, **kwargs):
            calls.append(kwargs)
            raise error

    monkeypatch.setattr(alerce, "Alerce", Client)
    monkeypatch.setattr(alerce, "sleep", sleeps.append)
    with pytest.raises(type(error)) as exc:
        alerce.fetch_field(CONFIG["fields"][0], CONFIG)
    assert exc.value is error
    assert (len(calls), sleeps) == (1, [])


def test_failing_field_keyed_and_other_fields_kept(tmp_path, monkeypatch):
    sleeps = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            if kwargs["ra"] == 58.9:
                raise api_error(502)
            return FIXTURE if kwargs["ra"] in (150.1083, 9.45) else []

    monkeypatch.setattr(alerce, "Alerce", Client)
    monkeypatch.setattr(alerce, "sleep", sleeps.append)
    out = tmp_path / "objects"
    out.mkdir()
    since = {"150.1083,2.2336": 61000.0, "58.9,-49.32": 61000.0, "9.45,-44.025": 61000.0}
    (out / "2026-11-06.header.json").write_text(json.dumps({"date": "2026-11-06", "brokers": {"alerce": {"lastmjd": since}}}))
    (out / "2026-11-06.jsonl.gz").write_bytes(gzip.compress(b""))
    path = ingest_all.run(CONFIG, AT, out, {"alerce": (alerce.records, alerce.fetch_field)})
    entry = json.loads((out / "2026-11-07.header.json").read_text())["brokers"]["alerce"]
    assert entry["errors"] == [
        "APIError: {'Error code': 502, 'Message': 'Unknown API error.', 'Data': 'Unknown API error.'} (field 58.9,-49.32)"
    ]
    assert sleeps == [30, 90]
    assert (entry["rows"], entry["calls"], entry["status"]) == (2 * len(FIXTURE), len(CONFIG["fields"]), "ok")
    keys = [f"{f['ra']},{f['dec']}" for f in CONFIG["fields"]]
    assert list(entry["pages"]) == keys
    newest = max(row["lastmjd"] for row in FIXTURE)
    assert entry["lastmjd"] == {**dict.fromkeys(keys), "150.1083,2.2336": newest, "58.9,-49.32": 61000.0, "9.45,-44.025": newest}
    lines = gzip.decompress(path.read_bytes()).decode().splitlines()
    assert {json.loads(line)["id"] for line in lines} == {str(row["oid"]) for row in FIXTURE}


def test_fetch_attaches_newest_detection_per_row(monkeypatch, valid):
    calls = []

    class Client:
        def query_objects(self, **kwargs):
            return [{**FIXTURE[0], "oid": oid} for oid in [*COSMOS, 1]]

        def query_detections(self, oid, **kwargs):
            calls.append((oid, kwargs))
            if oid not in COSMOS:
                return []
            return [
                {"psfFlux": 1.0, "band": 2, "mjd": 61340.0},
                {"psfFlux": COSMOS[oid], "band": 3, "mjd": 61357.33454214936},
                {"psfFlux": 2.0, "band": 1, "mjd": 61350.0},
            ]

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = list(alerce.records(FIELD0, AT, fetch=alerce.fetch_field))
    assert calls == [(oid, {"format": "json", "survey": "lsst"}) for oid in [*COSMOS, 1]]
    expect = [{"mag": None, "band": "i", "mjd": 61357.33454214936, "flux_njy": f, "broker": "alerce"} for f in COSMOS.values()]
    expect[1]["mag"] = pytest.approx(23.2876, abs=1e-4)
    assert [r.get("latest") for r in got] == [*expect, None]
    for r in got:
        valid(r)


@pytest.mark.parametrize(("code", "band"), [(1, "g"), (2, "r"), (3, "i"), (4, "z"), (5, "y"), (6, "u")])
def test_detection_band_code_decodes(code, band):
    newest = {"psfFlux": 1757.7882, "band": code, "mjd": 61357.33454214936}
    assert record.from_alerce({**FIXTURE[0], "newest": newest}, AT)["latest"]["band"] == band


def test_fetch_reads_window_oldest_first(monkeypatch):
    calls = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            calls.append(kwargs)
            n = kwargs["page_size"]
            return [{"oid": i, "lastmjd": 61350.0 + kwargs["page"] + i / 1000} for i in range(n if kwargs["page"] < 3 else 1)]

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = alerce.fetch_field(CONFIG["fields"][0], {**CONFIG, "lastmjd": [61350.0, 61400.0]})
    assert [c["page"] for c in calls] == [1, 2, 3]
    assert {c["order_mode"] for c in calls} == {"ASC"}
    assert len(got) == 2 * CONFIG["n"] + 1
    paged = alerce.paging({"150.1083,2.2336": got}, {**FIELD0, "since": {"150.1083,2.2336": 61350.0}}, set())
    assert paged["pages"] == {"150.1083,2.2336": 3}


def test_records_pass_lastmjd_range_from_since(monkeypatch):
    calls = []

    class Client:
        def query_objects(self, **kwargs):
            calls.append(kwargs)
            return []

    monkeypatch.setattr(alerce, "Alerce", Client)
    assert list(alerce.records({**CONFIG, "since": {"150.1083,2.2336": 61350.5}}, AT)) == []
    assert [c.get("lastmjd") for c in calls] == [[61350.5, pytest.approx(61351.25 + 37 / 86400)], *[None] * 7]


def test_fetch_reaches_watermark_past_fifty_pages(monkeypatch):
    pages = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            pages.append(kwargs["page"])
            return [{"oid": 1, "lastmjd": 61400.0 - kwargs["page"] / 1000}] if kwargs["page"] <= 120 else []

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = alerce.fetch_field(CONFIG["fields"][0], {**FIELD0, "n": 1, "lastmjd": [61350.0, 61400.0]})
    assert pages == list(range(1, 122))
    assert alerce.paging({"150.1083,2.2336": got}, {**FIELD0, "n": 1, "since": {"150.1083,2.2336": 61350.0}}, set()) == {
        "pages": {"150.1083,2.2336": 121},
        "truncated": False,
        "lastmjd": {"150.1083,2.2336": 61400.0 - 1 / 1000},
    }


def test_fetch_stops_at_ceiling_and_records_gap(monkeypatch):
    pages = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            pages.append(kwargs["page"])
            return [{"oid": 1, "lastmjd": 61400.0 - kwargs["page"] / 1000}]

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = alerce.fetch_field(CONFIG["fields"][0], {**FIELD0, "n": 1, "lastmjd": [61350.0, 61400.0]})
    assert pages == list(range(1, 401))
    assert alerce.paging({"150.1083,2.2336": got}, {**FIELD0, "n": 1, "since": {"150.1083,2.2336": 61350.0}}, set()) == {
        "pages": {"150.1083,2.2336": 400},
        "truncated": True,
        "lastmjd": {"150.1083,2.2336": 61350.0},
        "gap": {"150.1083,2.2336": [61350.0, 61400.0 - 400 / 1000]},
    }


@pytest.mark.parametrize(("deadline", "pages", "detected"), [(2, [1, 2], []), (5, [1, 2, 3], [0, 1])])
def test_fetch_stops_paging_and_detections_at_deadline(monkeypatch, deadline, pages, detected):
    now, queried, looked_up = [0], [], []

    class Client:
        def query_objects(self, **kwargs):
            now[0] += 1
            queried.append(kwargs["page"])
            first = (kwargs["page"] - 1) * 2
            return [{"oid": i, "lastmjd": 61400.0} for i in range(first, first + (2 if kwargs["page"] < 3 else 1))]

        def query_detections(self, oid, **kwargs):
            now[0] += 1
            looked_up.append(oid)
            return [{"mjd": 61400.0}]

    monkeypatch.setattr(alerce, "Alerce", Client)
    monkeypatch.setattr(alerce, "monotonic", lambda: now[0])
    got = alerce.fetch_field(CONFIG["fields"][0], {**CONFIG, "n": 2, "deadline": deadline})
    assert (queried, looked_up) == (pages, detected)
    assert [(row["oid"], row["newest"]) for row in got] == [(i, {"mjd": 61400.0}) for i in detected]


@pytest.mark.parametrize("window", [{}, {"lastmjd": [61350.0, 61400.0]}])
@pytest.mark.parametrize("short", [0, 1])
def test_fetch_stops_on_short_page(monkeypatch, short, window):
    pages = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            pages.append(kwargs["page"])
            return [{"oid": 1, "page": kwargs["page"], "lastmjd": 61400.0}] * (kwargs["page_size"] if kwargs["page"] < 3 else short)

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = alerce.fetch_field(CONFIG["fields"][0], {**CONFIG, **window})
    assert pages == [1, 2, 3]
    assert [row["page"] for row in got] == [1] * CONFIG["n"] + [2] * CONFIG["n"] + [3] * short


@pytest.mark.parametrize(
    ("extra", "fetched", "looked"),
    [({}, 9, [0, 1]), ({"lastmjd": [61350.0, 61400.0]}, 9, [0, 1, 2, 3]), ({"backfill": True}, 9, list(range(9)))],
)
def test_fetch_looks_up_detections_only_for_new_rows(monkeypatch, extra, fetched, looked):
    looked_up = []

    class Client:
        def query_objects(self, **kwargs):
            first = (kwargs["page"] - 1) * 2
            return [{"oid": i, "lastmjd": 61354.0 - i} for i in range(first, first + (2 if kwargs["page"] < 5 else 1))]

        def query_detections(self, oid, **kwargs):
            looked_up.append(oid)
            return [{"mjd": 61400.0}]

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = alerce.fetch_field(CONFIG["fields"][0], {**CONFIG, "n": 2, **extra})
    assert looked_up == looked
    assert [(row["oid"], row["newest"]) for row in got] == [(i, {"mjd": 61400.0} if i in looked else None) for i in range(fetched)]


def test_fetch_stops_at_page_cap(monkeypatch):
    pages = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            pages.append(kwargs["page"])
            return [{"oid": 1}] * kwargs["page_size"]

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = alerce.fetch_field(CONFIG["fields"][0], CONFIG)
    assert pages == list(range(1, 51))
    assert len(got) == 50 * CONFIG["n"]


@pytest.mark.parametrize("extra", [{}, {"lastmjd": [61350.0, 61400.0]}, {"backfill": True}])
def test_limit_fetches_one_full_page(monkeypatch, extra):
    pages, looked_up = [], []

    class Client:
        def query_objects(self, **kwargs):
            pages.append(kwargs["page"])
            return [{"oid": i, "lastmjd": 61400.0} for i in range(kwargs["page_size"])]

        def query_detections(self, oid, **kwargs):
            looked_up.append(oid)
            return []

    monkeypatch.setattr(alerce, "Alerce", Client)
    got = alerce.fetch_field(CONFIG["fields"][0], {**CONFIG, "n": 5, "limit": 5, **extra})
    assert (pages, looked_up) == ([1], list(range(5)))
    assert len(got) == 5


def test_backfill_pages_past_cap_until_short_page(monkeypatch):
    pages = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            pages.append(kwargs["page"])
            return [{"oid": 1, "lastmjd": 61000.0}] * (kwargs["page_size"] if kwargs["page"] < 60 else 0)

    monkeypatch.setattr(alerce, "Alerce", Client)
    config = {**FIELD0, "since": None, "backfill": True}
    got = alerce.fetch_field(CONFIG["fields"][0], config)
    assert pages == list(range(1, 61))
    assert len(got) == 59 * CONFIG["n"]
    assert alerce.paging({"150.1083,2.2336": got}, config, set()) == {
        "pages": {"150.1083,2.2336": 60},
        "truncated": False,
        "lastmjd": {"150.1083,2.2336": 61000.0},
    }


def test_backfill_reads_gap_oldest_first(monkeypatch):
    calls = []

    class Client(Stub):
        def query_objects(self, **kwargs):
            calls.append(kwargs)
            return [{**FIXTURE[0], "lastmjd": 61000.5}] * (kwargs["page_size"] if kwargs["page"] < 60 else 0)

    monkeypatch.setattr(alerce, "Alerce", Client)
    config = {**FIELD0, "since": None, "backfill": True, "gap": {"150.1083,2.2336": [61000.0, 61001.0]}}
    assert len(list(alerce.records(config, AT))) == 59 * CONFIG["n"]
    assert [c["page"] for c in calls] == list(range(1, 61))
    assert all(c["lastmjd"] == [61000.0, 61001.0] and c["order_mode"] == "ASC" for c in calls)


def test_paging_newest_lastmjd_per_field():
    config = {**CONFIG, "fields": CONFIG["fields"][:3], "n": 1, "since": {"150.1083,2.2336": 61000.0, "58.9,-49.32": 61003.0}}
    capped = [{"lastmjd": 61000.0 + i / 1000} for i in range(400)]
    got = alerce.paging({"150.1083,2.2336": capped, "58.9,-49.32": [{"lastmjd": 61002.0}], "9.45,-44.025": []}, config, set())
    assert got["pages"] == {"150.1083,2.2336": 400, "58.9,-49.32": 1, "9.45,-44.025": 1}
    assert got["truncated"] is True
    assert got["lastmjd"] == {"150.1083,2.2336": 61000.0 + 399 / 1000, "58.9,-49.32": 61003.0, "9.45,-44.025": None}
    assert "gap" not in got


def test_paging_cap_records_gap_and_keeps_watermark():
    config = {**CONFIG, "fields": CONFIG["fields"][:2], "n": 1, "since": {"150.1083,2.2336": 60999.5}}
    capped = [{"lastmjd": 61000.0 + i / 100} for i in range(400)]
    got = alerce.paging({"150.1083,2.2336": capped, "58.9,-49.32": capped[:50]}, config, set())
    assert got["pages"] == {"150.1083,2.2336": 400, "58.9,-49.32": 50}
    assert got["truncated"] is True
    assert got["gap"] == {"150.1083,2.2336": [60999.5, 61000.0]}
    assert got["lastmjd"] == {"150.1083,2.2336": 60999.5, "58.9,-49.32": 61000.49}
    assert alerce.paging({"150.1083,2.2336": capped[:1], "58.9,-49.32": capped[:50]}, config, set())["truncated"] is True


def test_paging_failed_or_not_called_keeps_since():
    config = {**CONFIG, "since": {"150.1083,2.2336": 61000.0, "58.9,-49.32": 61001.0}}
    results = {"9.45,-44.025": [{"lastmjd": 61003.0}], "150.1083,2.2336": [{"lastmjd": 61002.0}]}
    got = alerce.paging(results, config, {"150.1083,2.2336"})
    assert list(got["pages"]) == ["150.1083,2.2336", "9.45,-44.025"]
    assert got["lastmjd"] == {
        "150.1083,2.2336": 61000.0,
        "58.9,-49.32": 61001.0,
        "9.45,-44.025": 61003.0,
        "52.9792,-28.1167": None,
        "63.6,-47.6": None,
        "35.575,-4.8167": None,
        "187.4446,8.0006": None,
        "320.0,15.0": None,
    }


def test_records_share_minutes_left_across_fields(monkeypatch):
    now, deadlines = [0.0], []

    def fetch(field, config):
        deadlines.append(config["deadline"])
        if len(deadlines) > 1:
            now[0] = config["deadline"]
        return []

    monkeypatch.setattr(alerce, "monotonic", lambda: now[0])
    assert list(alerce.records({**CONFIG, "deadline": 80}, AT, fetch=fetch)) == []
    assert deadlines == [10, *(pytest.approx(80 * i / 7) for i in range(1, 8))]


def test_records_call_oldest_since_first():
    calls = []
    since = {"9.45,-44.025": 61002.0, "150.1083,2.2336": None, "320.0,15.0": 61003.0, "58.9,-49.32": 61001.0}
    assert list(alerce.records({**CONFIG, "since": since}, AT, fetch=lambda field, config: calls.append(field) or [])) == []
    assert [f"{f['ra']},{f['dec']}" for f in calls] == [
        "58.9,-49.32",
        "9.45,-44.025",
        "320.0,15.0",
        "150.1083,2.2336",
        "52.9792,-28.1167",
        "63.6,-47.6",
        "35.575,-4.8167",
        "187.4446,8.0006",
    ]


@pytest.mark.live
def test_live_field_validates(valid):
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    since = Time(at[:19], format="isot", scale="utc").tai.mjd - 3  # pyright: ignore[reportAttributeAccessIssue]
    config = {**CONFIG, "fields": CONFIG["fields"][1:2], "since": {"58.9,-49.32": since}}
    calls, results = [], {}

    def fetch(field, config):
        calls.append(field)
        results[f"{field['ra']},{field['dec']}"] = alerce.fetch_field(field, config)
        return results[f"{field['ra']},{field['dec']}"]

    got = list(alerce.records(config, at, fetch=fetch))
    assert got
    assert calls == [CONFIG["fields"][1]]
    for r in got:
        valid(r)
    paged = alerce.paging(results, config, set())
    print(paged["pages"])
    assert paged["truncated"] is False
    assert "58.9,-49.32" in paged["pages"]
