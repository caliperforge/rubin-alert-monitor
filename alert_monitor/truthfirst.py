import gzip
import json
from datetime import UTC, datetime
from math import ceil
from pathlib import Path

from jsonschema import Draft202012Validator

from alert_monitor import ingest, ingest_all, merge, tns
from alert_monitor.sources import alerce, antares, fink, lasair, pittgoogle

RADIUS = 2
UNCLASSIFIED = 500
OUT = Path("data/truthfirst")


def _cone(source):
    return lambda ra, dec, at, fetch, spent: (list(source.cone(ra, dec, RADIUS, at, fetch=fetch)), None)


def _lasair(ra: float, dec: float, at: str, fetch, spent: int) -> tuple[list[dict], str | None]:
    return lasair.batch([(ra, dec)], RADIUS, at, fetch=fetch, spent=spent)


SOURCES = {
    "fink": (_cone(fink), ingest.fetch_field),
    "alerce": (_cone(alerce), alerce.fetch_field),
    "antares": (_cone(antares), antares.fetch),
    "lasair": (_lasair, lasair.fetch),
}


class _Counted:
    def __init__(self, fetch):
        self.fetch, self.calls = fetch, 0

    def __call__(self, *args):
        self.calls += 1
        return self.fetch(*args)


def _ask(look, fetch, rows: list[dict], at: str) -> tuple[list[dict], dict]:
    counted, got, asked, found, stop = _Counted(fetch), [], 0, 0, None
    try:
        for row in rows:
            records, stop = look(row["ra"], row["dec"], at, counted, counted.calls)
            if stop:
                break
            got += records
            asked += 1
            found += bool(records)
    except Exception as exc:  # noqa: BLE001
        stop = f"{type(exc).__name__}: {exc}"
    return got, {"asked": asked, "found": found, "calls": counted.calls, "stop": stop}


def _pitt(got: list[dict], at: str, pitt) -> tuple[list[dict], dict]:
    ids = {r["id"] for r in got if r["id"].isdigit()}
    counted, picked, stop = _Counted(pitt), [], None
    try:
        if ids:
            config = {"ours": got, "last_run": lasair.mjd("2026-01-01T00:00:00Z")}
            picked = list(pittgoogle.records(config, at, fetch=counted))
    except Exception as exc:  # noqa: BLE001
        stop = f"{type(exc).__name__}: {exc}"
    return picked, {"asked": len(ids), "found": len({r["id"] for r in picked}), "calls": counted.calls, "stop": stop}


def run(rows: list[dict], at: str, out_dir: Path = OUT, sources=SOURCES, pitt=pittgoogle.fetch, limit: int | None = None) -> None:
    rubin = [
        {**r, "ra": float(r["ra"]), "dec": float(r["dec"])}
        for r in rows
        if "Rubin" in (r["reporting_group"], r["source_group"])
    ]
    classified = [r for r in rubin if r["type"]]
    unclassified = sorted((r for r in rubin if not r["type"]), key=lambda r: r["discoverydate"], reverse=True)
    names = [r["name"] for r in unclassified]
    previous = sorted(p for p in out_dir.glob("*.header.json") if p.name[:10] < at[:10])
    last = json.loads(previous[-1].read_text())["brokers"] if previous else {}
    got, brokers, sample = [], {}, classified[:limit]
    for broker, (look, fetch) in sources.items():
        name = last.get(broker, {}).get("next")
        start = names.index(name) if name in names else 0
        found, brokers[broker] = _ask(look, fetch, sample + unclassified[start : start + (limit or UNCLASSIFIED)], at)
        done = max(brokers[broker]["asked"] - len(sample), 0)
        brokers[broker]["next"] = names[start + done] if start + done < len(names) else None
        brokers[broker]["cycle_days"] = ceil(len(names) / done) if done else None
        got += found
    picked, brokers["pittgoogle"] = _pitt(got, at, pitt)
    merged = merge.merge(got + picked)
    validate = Draft202012Validator(ingest_all.SCHEMA).validate
    for r in merged:
        validate(r)
    lines = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in merged)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{at[:10]}.jsonl.gz").write_bytes(gzip.compress(lines.encode(), mtime=0))
    header = {"date": at[:10], "classified": len(classified), "unclassified": len(names), "brokers": brokers}
    (out_dir / f"{at[:10]}.header.json").write_text(json.dumps(header))


def main() -> None:
    if (rows := tns.fetch("tns_public_objects.csv.zip")) is None:
        return
    run(rows, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), limit=ingest.load_config().get("limit"))


if __name__ == "__main__":
    main()
