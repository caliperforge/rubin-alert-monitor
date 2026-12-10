from datetime import datetime

from google.cloud import bigquery

from alert_monitor import record
from alert_monitor.sources import lasair

CAP = 10**9
BATCH = 50_000
BANDS = "ugrizy"
LATEST = """
FROM `pitt-alert-broker.lsst.{}`
WHERE diaObjectId IN UNNEST(@ids) AND kafkaPublishTimestamp >= @since
QUALIFY ROW_NUMBER() OVER (PARTITION BY diaObjectId ORDER BY kafkaPublishTimestamp DESC) = 1"""
SUPERNNOVA = "SELECT diaObjectId, predicted_class, prob_class0, prob_class1" + LATEST.format("supernnova")
UPSILON = "SELECT diaObjectId, " + ", ".join(f"{b}_label, {b}_probability" for b in BANDS) + LATEST.format("upsilon")


def fetch(sql: str, ids: list[int], since: datetime, client=None) -> list[dict]:
    client = client or bigquery.Client()
    batches = [
        [bigquery.ArrayQueryParameter("ids", "INT64", ids[i : i + BATCH]), bigquery.ScalarQueryParameter("since", "TIMESTAMP", since)]
        for i in range(0, len(ids), BATCH)
    ]
    dry = [client.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False, query_parameters=p)) for p in batches]
    total = sum(d.total_bytes_processed for d in dry)  # pyright: ignore[reportCallIssue, reportArgumentType]
    if total > CAP:
        raise ValueError(f"dry run would scan {total} bytes, over the cap of {CAP}")
    return [dict(row.items()) for p in batches for row in client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=p)).result()]


def supernnova(row: dict) -> list[tuple[str, float]]:
    c = row["predicted_class"]
    return [] if c is None else [(("Ia", "non-Ia")[c], row[f"prob_class{c}"])]


def upsilon(row: dict) -> list[tuple[str, float]]:
    scored = [b for b in BANDS if row[f"{b}_probability"] is not None]
    best = max(scored, key=lambda b: row[f"{b}_probability"], default=None)
    return [] if best is None else [(row[f"{best}_label"], row[f"{best}_probability"])]


def records(config: dict, at: str, fetch=fetch):
    ours: dict[str, dict] = {}
    for r in config["ours"]:
        if r["id"].isdigit():
            ours.setdefault(r["id"], r)
    since = lasair.mjd(at) - 7 if config.get("last_run") is None else config["last_run"]
    ids, window = [int(i) for i in ours], datetime.fromisoformat(record.iso(since))
    picks: dict[int, list[tuple[str, float]]] = {}
    for sql, pick in ((SUPERNNOVA, supernnova), (UPSILON, upsilon)):
        for row in fetch(sql, ids, window):
            picks.setdefault(row["diaObjectId"], []).extend(pick(row))
    for i, r in ours.items():
        if picks.get(int(i)):
            yield record.from_pittgoogle(r, picks[int(i)], at)
