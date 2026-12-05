import csv
import json
from collections import Counter
from math import inf
from pathlib import Path

from alert_monitor import labels, tns, truth

TRUTH = truth.OUT
OUT = Path("data/scores.json")
BUCKETS = (("0-7", 0, 7), ("8-30", 8, 30), ("31-100", 31, 100), ("101-200", 101, 200), (">200", 201, inf))


def _bucket(days_watched: float) -> str:
    days = int(days_watched)
    return next(name for name, lo, hi in BUCKETS if lo <= days <= hi)


def _tns_date(tns_csv: Path) -> str | None:
    if not tns_csv.exists():
        return None
    with tns_csv.open(newline="") as f:
        return max(row["lastmodified"][:10] for row in csv.DictReader(f))


def _shares(c: Counter) -> dict:
    n = c["n"]
    return {"n": n, "right": c["right"] / n if n else None, "unknown": c["unknown"] / n if n else None}


def _thrown_away(c: Counter) -> dict:
    n, k = c["sn_n"], c["thrown_away_n"]
    return {"sn_n": n, "thrown_away_n": k, "thrown_away": k / n if n else None}


def build(
    truth_json: Path = TRUTH, objects: Path = truth.OBJECTS, tns_csv: Path = tns.OUT, truthfirst: Path = truth.TRUTHFIRST
) -> dict:
    days = sorted(objects.glob("*.jsonl.gz"))
    if not days:
        raise FileNotFoundError(f"no *.jsonl.gz in {objects}")
    records = {source: {r["id"]: r for r in truth._newest(folder)} for source, folder in (("fields", objects), ("pull", truthfirst))}
    tally = {broker: {name: Counter() for name, _, _ in BUCKETS} for broker in labels.TABLE if broker != "tns"}
    left_out, counted = Counter(), Counter()
    for row in json.loads(truth_json.read_text()):
        if "truth" in row:
            counted[row["truth"]["source"]] += 1
            continue
        if row["type"] == "none":
            continue
        counted[row["from"]] += 1
        if (cls := labels.normalise("tns", row["type"])) == "unknown":
            left_out[row["type"]] += 1
            continue
        record = records[row["from"]][row["id"]]
        latest = {}
        for label in sorted(record["labels"], key=lambda label: label["at"]):
            latest[label["broker"]] = label
        for broker, label in latest.items():
            c = tally[broker][_bucket(record["days_watched"])]
            c.update(n=1, right=label["label"] == cls, unknown=label["label"] == "unknown")
            if cls == "sn":
                c.update(sn_n=1, thrown_away_n=label["label"] == "moving" or (broker == "alerce" and label["raw"] == "bogus"))
    return {
        "date": days[-1].name.removesuffix(".jsonl.gz"),
        "tns_date": _tns_date(tns_csv),
        "left_out": dict(left_out),
        "brokers": {broker: {name: _shares(c) for name, c in buckets.items()} for broker, buckets in tally.items()},
        "thrown_away": {broker: {name: _thrown_away(c) for name, c in buckets.items()} for broker, buckets in tally.items()},
        "truth": {
            "n": counted["fields"] + counted["pull"],
            "fields": counted["fields"],
            "pull": counted["pull"],
            "bts": counted["bts"],
            "zlions": counted["zlions"],
        },
    }


def write(scores: dict, out: Path = OUT) -> None:
    out.write_text(json.dumps(scores, separators=(",", ":")))


if __name__ == "__main__":
    write(build())
