import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from itertools import cycle, islice
from pathlib import Path
from urllib.error import HTTPError

from alert_monitor import ingest, tns
from alert_monitor.sources import alerce, antares, pittgoogle

RADIUS = 2
CEILING = 3000
HOUR = 3600
SLOW = 5
SINCE = datetime(2026, 1, 1, tzinfo=UTC)
NO_IDS = "no Rubin ids from fink or alerce"
OUT = Path("results/broker_limits.md")
DOCS = {
    "fink": "radius cap 5 degrees, default 1000 alerts per call, https://api.lsst.fink-portal.org",
    "alerce": "none published, https://alerce.readthedocs.io/en/latest/apis.html",
    "antares": "cone radius under 1 degree, 60 s client timeout, https://api.antares.noirlab.edu/v2",
    "pittgoogle": "BigQuery: queue of 1,000 queries, 6 h per query, 200 TiB a day, https://cloud.google.com/bigquery/quotas",
}


def rubin(rows: list[dict]) -> list[dict]:
    return [
        r
        for r in rows
        if "Rubin" in (r["reporting_group"], r["source_group"]) and r["type"] and r["discoverydate"].startswith("2026")
    ]


def measure(call, objects: list, ceiling: int, clock=time.monotonic) -> dict:
    start, times, answers, refusal = clock(), [], [], None
    for n, obj in enumerate(islice(cycle(objects), ceiling), 1):
        if (began := clock()) - start >= HOUR:
            break
        try:
            got = call(obj)
        except HTTPError as exc:
            refusal = f"call {n}: HTTP {exc.code}: {exc.read().decode()}"
            break
        except Exception as exc:  # noqa: BLE001
            refusal = f"call {n}: {type(exc).__name__}: {exc}"
            break
        times.append(clock() - began)
        if n <= len(objects):
            answers.append(got)
    seconds = clock() - start
    median = statistics.median(times[: len(objects)] or [0])
    slow = next((f"call {n}: {t:.1f} s" for n, t in enumerate(times, 1) if t > SLOW * median), None)
    return {
        "answered": len(times),
        "seconds": seconds,
        "per_hour": len(times) / seconds * HOUR if seconds else 0,
        "refusal": refusal,
        "slow": slow,
        "answers": answers,
    }


def probe(objects: list[dict], calls: dict, lookup, ceiling: int = CEILING) -> dict:
    with ThreadPoolExecutor() as pool:
        running = {name: pool.submit(measure, call, objects, ceiling) for name, call in calls.items()}
    results = {name: run.result() for name, run in running.items()}
    ids = sorted(
        {int(row["r:diaObjectId"]) for rows in results["fink"]["answers"] for row in rows}
        | {int(row["oid"]) for rows in results["alerce"]["answers"] for row in rows}
    )
    results["pittgoogle"] = measure(lookup, ids, len(ids))
    if not ids:
        results["pittgoogle"]["refusal"] = NO_IDS
    return results


def note(results: dict, day: date, count: int, out: Path = OUT) -> None:
    lines = [
        f"Broker limits on {day}, probed with {count} classified Rubin objects on TNS.",
        "",
        "| broker | calls answered | seconds | calls per hour | limit | first slow call | documented limit |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, r in results.items():
        limit = " ".join((r["refusal"] or f"none in {r['answered']} calls").split()).replace("|", "\\|")
        lines.append(
            f"| {name} | {r['answered']} | {r['seconds']:.0f} | {r['per_hour']:.0f} | {limit} "
            f"| {r['slow'] or 'none'} | {DOCS[name]} |"
        )
    out.write_text("\n".join(lines) + "\n")


def main() -> None:
    rows = tns.fetch("tns_public_objects.csv.zip", [*tns.COLUMNS, "reporting_group", "source_group"])
    if rows is None:
        sys.exit(1)
    objects = [{"ra": float(r["ra"]), "dec": float(r["dec"])} for r in rubin(rows)]
    cone = {**ingest.load_config(), "radius": RADIUS}
    calls = {
        "fink": lambda o: ingest.fetch_field(o, cone),
        "alerce": lambda o: alerce.fetch_field(o, cone),
        "antares": lambda o: antares.fetch(antares.query(o["ra"], o["dec"], RADIUS / 3600, 0), 10),
    }
    results = probe(objects, calls, lambda i: pittgoogle.fetch(pittgoogle.SUPERNNOVA, [i], SINCE))
    note(results, date.today(), len(objects))


if __name__ == "__main__":
    main()
