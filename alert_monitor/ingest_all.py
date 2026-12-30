import gzip
import json
import math
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from jsonschema import Draft202012Validator, ValidationError

from alert_monitor import ingest, labels, merge
from alert_monitor.sources import alerce, antares, fink, lasair, pittgoogle

SCHEMA = json.loads((Path(__file__).parents[1] / "tests" / "fixtures" / "sky-schema" / "object.json").read_text())
SOURCES = {
    "fink": (fink.records, ingest.fetch_field),
    "alerce": (alerce.records, alerce.fetch_field),
    "lasair": (lasair.records, lasair.fetch),
    "antares": (antares.records, antares.fetch),
    "pittgoogle": (pittgoogle.records, pittgoogle.fetch),
}


class Capped(Exception):
    pass


def _broker(broker: str, records, fetch, config: dict, at: str) -> tuple[list[dict], dict]:
    errors: list[tuple[Exception, str]] = []
    calls = 0
    results: dict[str, list[dict]] = {}
    failed: set[str] = set()
    skipped = {}
    stopped = False
    start = monotonic()
    deadline = start + config["caps"][broker] * 60
    print(f"{broker} start", file=sys.stderr)

    def tracked(*args):
        nonlocal calls, stopped
        if monotonic() >= deadline:
            stopped = True
            raise Capped
        calls += 1
        key = f"{args[0]['ra']},{args[0]['dec']}" if broker == "alerce" else ""
        try:
            result = fetch(*args)
        except lasair.Skipped:
            raise
        except Exception as exc:
            if broker != "alerce":
                errors.append((exc, ""))
                raise
            errors.append((exc, f" (field {key})"))
            failed.add(key)
            result = []
        if broker == "alerce":
            results[key] = result
        if monotonic() >= deadline:
            stopped = True
        return result

    got: list[dict] = []
    try:
        got.extend(records({**config, "deadline": deadline}, at, fetch=tracked))
    except Capped:
        pass
    except lasair.Skipped as exc:
        got, skipped = [], {"skipped": str(exc)}
    except Exception as exc:  # noqa: BLE001
        got = []
        failed.update(results)
        if all(exc is not e for e, _ in errors):
            errors.append((exc, ""))
    minutes = round((monotonic() - start) / 60, 1)
    entry = {
        "rows": len(got),
        "errors": [f"{type(e).__name__}: {e}{where}" for e, where in errors]
        + [f"Truncated: {k} filled {p} pages" for k, p in (alerce.capped(results, config) if broker == "alerce" else {}).items()]
        + ([f"stopped at cap after {calls} calls, {minutes} min"] if stopped else []),
        "calls": calls,
        "minutes": minutes,
        "unmapped": labels.unmapped(got).get(broker, {}),
        **(alerce.paging(results, config, failed) if broker == "alerce" else {}),
        **(lasair.watermark(len(got), config, bool(errors or skipped or stopped), at) if broker == "lasair" else {}),
        **skipped,
    }
    print(f"{broker} end: {calls} calls, {len(got)} rows, {minutes} min", file=sys.stderr)
    return got, entry


def _fresh(rows: list[dict], before: dict, seen: set[str], at: str) -> dict:
    newest = max((r["t_last"] for r in rows), default=None)
    stale = newest is not None and before.get("newest") is not None and newest <= before["newest"]
    days = None if newest is None else (datetime.fromisoformat(at) - datetime.fromisoformat(newest)).days
    return {
        "newest": newest,
        "new_ids": len({r["id"] for r in rows} - seen),
        "stale": stale,
        "behind_days": days,
        "behind": days is not None and days > 3,
    }


def _status(entry: dict, brokers: dict) -> str:
    if "skipped" in entry or (entry["errors"] and not entry["rows"]):
        return "error"
    if entry["new_ids"]:
        return "ok"
    return "suspect" if any(e["new_ids"] for e in brokers.values()) else "quiet"


def _why(error: str) -> str:
    api = re.match(r"^(\w+): \{'Error code': (\d+), 'Message': '([^']*)'", error)
    if api:
        return f"{api[1]} {api[2]}: {api[3]}"
    status = re.search(r"HTTP Error (\d+)", error)
    return status[1] if status else error.split(":")[0]


def _summary(day: str, brokers: dict, headers: list[dict]) -> str:
    moved = any(e["newest"] and not e["stale"] for e in brokers.values())
    stale = [
        b for b, e in brokers.items()
        if moved and e["stale"] and [h.get(b, {}).get("stale") for h in headers[-2:]] == [True, True]
    ]
    counts = ", ".join(f"{b} {e['new_ids']} new" for b, e in brokers.items())
    behind = ", ".join(f"{b} {e['behind_days']} d" for b, e in brokers.items() if e["behind"])
    failing = ", ".join(f"{b} ({_why(e['errors'][0])})" for b, e in brokers.items() if e["errors"] and not e["rows"])
    return (
        f"{day}: {counts}"
        + (f"; stale 3 days: {', '.join(stale)}" if stale else "")
        + (f"; behind: {behind}" if behind else "")
        + (f"; failing: {failing}" if failing else "")
    )


def _nan_to_null(row: dict) -> dict:
    return {k: None if v == "nan" or (isinstance(v, float) and math.isnan(v)) else v for k, v in row.items()}


def _valid(merged: list[dict], brokers: dict) -> list[dict]:
    validate = Draft202012Validator(SCHEMA).validate
    kept = []
    for r in merged:
        try:
            validate(r)
        except ValidationError as exc:
            entry = brokers[r["source"]]
            entry["invalid"] = entry.get("invalid", 0) + 1
            entry.setdefault("invalid_error", exc.message)
        else:
            kept.append(r)
    return kept


def run(config: dict, at: str, out_dir: Path = Path("data/objects"), sources=SOURCES, backfill=False) -> Path:
    previous = sorted(p for p in out_dir.glob("*.header.json") if p.name[:10] < at[:10])
    headers = [json.loads(p.read_text())["brokers"] for p in previous]
    last = headers[-1].get("alerce", {}) if headers else {}
    since = None if backfill else last.get("lastmjd")
    seen: set[str] = set()
    if previous:
        day = gzip.decompress((out_dir / f"{previous[-1].name[:10]}.jsonl.gz").read_bytes()).decode()
        seen = {json.loads(line)["id"] for line in day.splitlines()}
    config = {
        **config,
        "since": since,
        "backfill": backfill,
        "gap": last.get("gap"),
        "last_run": headers[-1].get("lasair", {}).get("last_run") if headers else None,
        "fields": [{"ra": float(ra), "dec": float(dec)} for ra, dec in (k.split(",") for k in last["gap"])]
        if backfill and last.get("gap")
        else config["fields"],
    }
    got, brokers = [], {}
    for broker, (records, fetch) in sources.items():
        rows, brokers[broker] = _broker(broker, records, fetch, {**config, "ours": got}, at)
        brokers[broker] |= _fresh(rows, headers[-1].get(broker, {}) if headers else {}, seen, at)
        got += [_nan_to_null(r) for r in rows]
    if not got:
        raise RuntimeError(f"no broker returned rows: { {b: e['errors'] for b, e in brokers.items()} }")
    for e in brokers.values():
        e["status"] = _status(e, brokers)
    merged = merge.merge(got)
    lines = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in _valid(merged, brokers))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{at[:10]}.jsonl.gz"
    path.write_bytes(gzip.compress(lines.encode(), mtime=0))
    (out_dir / f"{at[:10]}.header.json").write_text(json.dumps({"date": at[:10], "brokers": brokers}))
    print(_summary(at[:10], brokers, headers))
    if os.environ.get("ALERT_MONITOR_SMOKE") != "1" and any(
        e["status"] in ("error", "suspect") and [h.get(b, {}).get("status") for h in headers[-1:]] == [e["status"]]
        for b, e in brokers.items()
    ):
        sys.exit(1)
    return path


if __name__ == "__main__":
    run(ingest.load_config(), datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), backfill="--backfill" in sys.argv)
