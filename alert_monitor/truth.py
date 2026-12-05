import csv
import gzip
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from alert_monitor import bts, merge, tns, truthfirst

OBJECTS = Path("data/objects")
TRUTHFIRST = truthfirst.OUT
OUT = Path("data/truth.json")


def _newest(folder: Path) -> list[dict]:
    days = sorted(folder.glob("*.jsonl.gz"))
    if not days:
        return []
    return [json.loads(line) for line in gzip.decompress(days[-1].read_bytes()).decode().splitlines()]


def _days(record: dict, row: dict) -> float | None:
    if not row["type"]:
        return None
    span = datetime.fromisoformat(row["lastmodified"]).replace(tzinfo=UTC) - datetime.fromisoformat(record["t_first"])
    return round(span.total_seconds() / 86400, 2)


def _pairs(records: list[dict], rows: list[dict]) -> Iterator[tuple[dict, dict, float]]:
    if not records or not rows:
        return
    idx, sep2d, _ = merge._coords(records).match_to_catalog_sky(merge._coords(rows))
    for record, i, sep in zip(records, idx, sep2d):
        if sep < merge.MATCH:
            yield record, rows[i], round(float(sep.arcsec), 2)  # pyright: ignore[reportArgumentType]


def _match(records: list[dict], rows: list[dict], source: str) -> list[dict]:
    return [
        {"id": record["id"], "tns": row["name"], "type": row["type"] or "none", "sep": sep, "days": _days(record, row), "from": source}
        for record, row, sep in _pairs(records, rows)
    ]


def _survey(records: list[dict], rows: list[dict], survey: str, source: str, types: dict) -> list[dict]:
    return [
        {
            "id": record["id"],
            "from": source,
            "name": row["name"],
            "sep": sep,
            "truth": {"class": row["class"], "source": survey, "redshift": row["redshift"]},
            "disagree": types.get((record["id"], source), "none") not in ("none", row["class"]),
        }
        for record, row, sep in _pairs(records, rows)
    ]


def _fields_first(fields: list[dict], pull: list[dict], key: str) -> list[dict]:
    names = {row[key] for row in fields}
    return fields + [row for row in pull if row[key] not in names]


def build(
    objects: Path = OBJECTS, tns_csv: Path = tns.OUT, truthfirst: Path = TRUTHFIRST, surveys: Path = bts.OUT
) -> list[dict]:
    caches = [path for path in (surveys / f"{survey}.csv" for survey in bts.URLS) if path.exists()]
    if not tns_csv.exists() and not caches:
        return []
    if not any(objects.glob("*.jsonl.gz")):
        raise FileNotFoundError(f"no *.jsonl.gz in {objects}")
    fields, pull = _newest(objects), _newest(truthfirst)
    found = []
    if tns_csv.exists():
        with tns_csv.open(newline="") as f:
            rows = [{**row, "ra": float(row["ra"]), "dec": float(row["dec"])} for row in csv.DictReader(f)]
        found = _fields_first(_match(fields, rows, "fields"), _match(pull, rows, "pull"), "tns")
    types = {(row["id"], row["from"]): row["type"] for row in found}
    for path in caches:
        rows = bts.rows(path.stem, path)
        found += _fields_first(_survey(fields, rows, path.stem, "fields", types), _survey(pull, rows, path.stem, "pull", types), "name")
    return found


def write(truth: list[dict], out: Path = OUT) -> None:
    out.write_text(json.dumps(truth, separators=(",", ":")))


if __name__ == "__main__":
    write(build())
