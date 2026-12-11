import csv
import io
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from alert_monitor import ingest

URL = "https://www.wis-tns.org/sites/default/files/tns_public_objects/"
MARKER = 'tns_marker{"tns_id":0,"type":"guest","name":"caliperforge rubin-alert-monitor"}'
OUT = Path("data/tns/objects.csv")
COLUMNS = ["name", "ra", "dec", "type", "redshift", "discoverydate", "lastmodified", "reporting_group", "source_group"]


def fetch(name: str, columns: list[str] = COLUMNS) -> list[dict] | None:
    req = Request(URL + name, headers={"User-Agent": MARKER})
    try:
        body = ingest.read_twice(urlopen, req)
    except HTTPError as exc:
        print(f"tns: {req.full_url} HTTP {exc.code}", file=sys.stderr)
        return None
    except OSError as exc:
        print(f"tns: {req.full_url} {exc}", file=sys.stderr)
        return None
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        text = zf.read(zf.namelist()[0]).decode()
    rows = csv.DictReader(io.StringIO(text.split("\n", 1)[1]))
    return [{c: row["declination" if c == "dec" else c] for c in columns} for row in rows]


def update(out: Path = OUT, day: date | None = None) -> None:
    rows = {}
    name = "tns_public_objects.csv.zip"
    if out.exists():
        with out.open(newline="") as f:
            rows = {row["name"]: row for row in csv.DictReader(f)}
        day = day or date.today() - timedelta(days=1)
        name = f"tns_public_objects_{day:%Y%m%d}.csv.zip"
    if (fetched := fetch(name)) is None:
        return
    rows |= {row["name"]: row for row in fetched}
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows[k] for k in sorted(rows))


if __name__ == "__main__":
    update()
