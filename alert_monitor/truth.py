import csv
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

from alert_monitor import merge, tns

OBJECTS = Path("data/objects")
OUT = Path("data/truth.json")


def _days(record: dict, row: dict) -> float | None:
    if not row["type"]:
        return None
    span = datetime.fromisoformat(row["lastmodified"]).replace(tzinfo=UTC) - datetime.fromisoformat(record["t_first"])
    return round(span.total_seconds() / 86400, 2)


def build(objects: Path = OBJECTS, tns_csv: Path = tns.OUT) -> list[dict]:
    if not tns_csv.exists():
        return []
    days = sorted(objects.glob("*.jsonl.gz"))
    if not days:
        raise FileNotFoundError(f"no *.jsonl.gz in {objects}")
    records = [json.loads(line) for line in gzip.decompress(days[-1].read_bytes()).decode().splitlines()]
    with tns_csv.open(newline="") as f:
        rows = [{**row, "ra": float(row["ra"]), "dec": float(row["dec"])} for row in csv.DictReader(f)]
    idx, sep2d, _ = merge._coords(records).match_to_catalog_sky(merge._coords(rows))
    return [
        {
            "id": record["id"],
            "tns": rows[i]["name"],
            "type": rows[i]["type"] or "none",
            "sep": round(float(sep.arcsec), 2),  # pyright: ignore[reportArgumentType]
            "days": _days(record, rows[i]),
        }
        for record, i, sep in zip(records, idx, sep2d)
        if sep < merge.MATCH
    ]


def write(truth: list[dict], out: Path = OUT) -> None:
    out.write_text(json.dumps(truth, separators=(",", ":")))


if __name__ == "__main__":
    write(build())
