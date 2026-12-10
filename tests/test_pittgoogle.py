import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
from google.cloud import bigquery

from alert_monitor.sources import pittgoogle

ROOT = Path(__file__).parents[1]
ROWS = json.loads((ROOT / "tests" / "fixtures" / "pittgoogle_rows.json").read_text())
AT = "2026-11-07T06:00:00Z"
COPIED = ("id", "ra", "dec", "t_first", "t_last", "n_obs", "days_watched")
IDS = [1001, 1002]
SINCE = datetime(2026, 10, 31, 6, tzinfo=UTC)
PARAMS = [bigquery.ArrayQueryParameter("ids", "INT64", IDS), bigquery.ScalarQueryParameter("since", "TIMESTAMP", SINCE)]


def far(id, ra=150.1):
    return {
        "schema_version": 0, "id": id, "lane": "far", "source": "fink", "ra": ra, "dec": 2.2, "t_first": "2026-11-01T00:00:00.000Z",
        "t_last": "2026-11-05T00:00:00.000Z", "n_obs": 4, "days_watched": 4.0,
        "labels": [{"broker": "fink", "label": "sn", "raw": "11", "score": 0.5, "at": AT}],
    }


OURS = [far("1001"), far("1002"), far("1003"), far("1004"), far("1001", ra=200.0), far("ZTF26abc")]


def replay(calls):
    def fetch(sql, ids, since):
        calls.append((sql, ids, since))
        return ROWS["supernnova" if sql == pittgoogle.SUPERNNOVA else "upsilon"]

    return fetch


def run(window=None, calls=None):
    got = pittgoogle.records({"ours": OURS, **(window or {})}, AT, fetch=replay([] if calls is None else calls))
    return {r["id"]: r for r in got}


class Job:
    def __init__(self, n, rows):
        self.total_bytes_processed, self.rows = n, rows

    def result(self):
        return self.rows


class Client:
    def __init__(self, n, rows=(), batches=()):
        self.n, self.rows, self.batches, self.calls = n, rows, list(batches), []

    def query(self, sql, job_config):
        self.calls.append((sql, job_config))
        return Job(self.n, self.batches.pop(0) if self.batches and not job_config.dry_run else self.rows)


def test_records_copy_ours_and_are_valid(valid):
    for i, r in run().items():
        ours = next(o for o in OURS if o["id"] == i)
        assert {k: r[k] for k in COPIED} == {k: ours[k] for k in COPIED}
        assert (r["source"], {label["broker"] for label in r["labels"]}) == ("pittgoogle", {"pittgoogle"})
        valid(r)


def test_labels_supernnova_first_then_best_upsilon_band():
    assert {i: [(lb["label"], lb["raw"], lb["score"]) for lb in r["labels"]] for i, r in run().items()} == {
        "1001": [("sn", "Ia", 0.91), ("variable", "CEPH_F", 0.85)],
        "1002": [("unknown", "non-Ia", 0.8), ("unknown", "NonVar", 0.7)],
        "1004": [("unknown", "QSO_like", 0.66)],
    }


def test_no_rows_yields_nothing():
    assert list(pittgoogle.records({"ours": OURS}, AT, fetch=lambda sql, ids, since: [])) == []


def test_over_cap_refused_after_dry_run_only():
    client = Client(pittgoogle.CAP + 1)
    with pytest.raises(ValueError, match=f"{pittgoogle.CAP + 1} bytes, over the cap of {pittgoogle.CAP}"):
        pittgoogle.fetch(pittgoogle.SUPERNNOVA, IDS, SINCE, client)
    [(sql, config)] = client.calls
    assert (sql, config.dry_run, config.use_query_cache, config.query_parameters) == (pittgoogle.SUPERNNOVA, True, False, PARAMS)


def test_at_cap_runs_real_query():
    client = Client(pittgoogle.CAP, [bigquery.Row((1001, 0), {"diaObjectId": 0, "predicted_class": 1})])
    assert pittgoogle.fetch(pittgoogle.SUPERNNOVA, IDS, SINCE, client) == [{"diaObjectId": 1001, "predicted_class": 0}]
    assert [(bool(c.dry_run), c.query_parameters) for _, c in client.calls] == [(True, PARAMS), (False, PARAMS)]


def test_ids_sent_in_batches_after_every_dry_run():
    ids = list(range(120_001))
    client = Client(1)
    assert pittgoogle.fetch(pittgoogle.SUPERNNOVA, ids, SINCE, client) == []
    params = [
        [bigquery.ArrayQueryParameter("ids", "INT64", s), bigquery.ScalarQueryParameter("since", "TIMESTAMP", SINCE)]
        for s in (ids[0:50_000], ids[50_000:100_000], ids[100_000:120_001])
    ]
    assert [(bool(c.dry_run), c.query_parameters) for _, c in client.calls] == [(True, p) for p in params] + [(False, p) for p in params]


def test_summed_dry_runs_over_cap_refused_before_any_real_query():
    client = Client(pittgoogle.CAP // 3 + 1)
    with pytest.raises(ValueError, match=f"{3 * (pittgoogle.CAP // 3 + 1)} bytes, over the cap of {pittgoogle.CAP}"):
        pittgoogle.fetch(pittgoogle.SUPERNNOVA, list(range(2 * pittgoogle.BATCH + 1)), SINCE, client)
    assert [c.dry_run for _, c in client.calls] == [True, True, True]


def test_batched_rows_merge_to_single_batch_records(monkeypatch):
    monkeypatch.setattr(pittgoogle, "BATCH", 2)
    sn, up = ROWS["supernnova"], ROWS["upsilon"]
    client = Client(1, batches=[sn[:2], sn[2:], up[:2], up[2:]])
    got = pittgoogle.records({"ours": OURS}, AT, fetch=lambda sql, ids, since: pittgoogle.fetch(sql, ids, since, client))
    assert {r["id"]: r for r in got} == run()
    assert [c.query_parameters[0].values for _, c in client.calls if not c.dry_run] == [[1001, 1002], [1003, 1004]] * 2


def test_no_ids_no_query():
    client = Client(1)
    assert (pittgoogle.fetch(pittgoogle.SUPERNNOVA, [], SINCE, client), client.calls) == ([], [])


@pytest.mark.parametrize(
    ("window", "since"),
    [({}, SINCE), ({"last_run": None}, SINCE), ({"last_run": 61340.5}, datetime(2026, 10, 27, 11, 59, 23, tzinfo=UTC))],
)
def test_both_tables_queried_for_our_ids_since(window, since):
    calls = []
    run(window, calls)
    assert calls == [(pittgoogle.SUPERNNOVA, [1001, 1002, 1003, 1004], since), (pittgoogle.UPSILON, [1001, 1002, 1003, 1004], since)]
    for sql, _, _ in calls:
        assert "diaObjectId IN UNNEST(@ids) AND kafkaPublishTimestamp >= @since" in sql


def test_credentials_path_never_surfaces(monkeypatch, capsys, caplog):
    secret = "/sentinel/pittgoogle-key.json"
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", secret)
    caplog.set_level(logging.DEBUG)
    run()
    with pytest.raises(ValueError) as refusal:
        pittgoogle.fetch(pittgoogle.UPSILON, IDS, SINCE, Client(pittgoogle.CAP + 1))
    out, err = capsys.readouterr()
    assert secret not in out + err + caplog.text + str(refusal.value)
