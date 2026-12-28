import csv
import io
import os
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
        print(
            f"tns: {req.full_url} HTTP {exc.code} server={exc.headers.get('server')} "
            f"retry-after={exc.headers.get('retry-after')}: {exc.read().decode(errors='replace')[:200]}",
            file=sys.stderr,
        )
        return None
    except OSError as exc:
        print(f"tns: {req.full_url} {exc}", file=sys.stderr)
        return None
    with zipfile.ZipFile(io.BytesIO(body)) as zf:
        text = zf.read(zf.namelist()[0]).decode()
    rows = csv.DictReader(io.StringIO(text.split("\n", 1)[1]))
    return [{c: row["declination" if c == "dec" else c] for c in columns} for row in rows]


def newest(rows: dict) -> str:
    return max((r["lastmodified"] for r in rows.values()), default="")[:10]


def update(out: Path = OUT, today: date | None = None) -> int:
    today = today or date.today()
    rows = {}
    if out.exists():
        with out.open(newline="") as f:
            rows = {row["name"]: row for row in csv.DictReader(f)}
    name = f"tns_public_objects_{today - timedelta(days=1):%Y%m%d}.csv.zip"
    if newest(rows) < f"{today - timedelta(days=2)}":
        name = "tns_public_objects.csv.zip"
    if (fetched := fetch(name)) is not None:
        rows |= {row["name"]: row for row in fetched}
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="") as f:
            writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows[k] for k in sorted(rows))
    if newest(rows) >= f"{today - timedelta(days=3)}":
        return 0
    if os.environ.get("ALERT_MONITOR_SMOKE") != "1":
        return 1
    print(f"tns: list is stale, newest lastmodified {newest(rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(update())
