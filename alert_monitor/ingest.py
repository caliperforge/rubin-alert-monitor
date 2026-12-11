import gzip
import json
import os
import subprocess
from datetime import date
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

URL = "https://api.lsst.fink-portal.org/api/v1/conesearch"
TIMEOUT = 90
FIELDS_PATH = Path(__file__).with_name("fields.json")
MAX_BYTES = 50_000_000


def read_twice(urlopen, req: Request) -> bytes:
    try:
        with urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read()
    except HTTPError:
        raise
    except OSError:
        with urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read()


def committed(path: Path) -> str:
    log = subprocess.run(
        ["git", "-C", str(path.parent), "log", "-1", "--format=%cs", "--", path.name], capture_output=True, text=True, check=False
    )
    return log.stdout.strip() or "never"


def load_config(path: Path = FIELDS_PATH) -> dict:
    config = json.loads(path.read_text())
    if (raw := os.environ.get("ALERT_MONITOR_LIMIT")) is None:
        return config
    if not raw.isdecimal() or int(raw) < 1:
        raise ValueError(f"ALERT_MONITOR_LIMIT must be a positive integer, got {raw!r}")
    return {**config, "n": int(raw), "limit": int(raw)}


def fetch_field(field: dict, config: dict) -> list[dict]:
    body = {
        "ra": field["ra"],
        "dec": field["dec"],
        "radius": config["radius"],
        "n": config["n"],
        "kind": "across",
        "columns": ",".join(config["columns"]),
        "output-format": "json",
    }
    req = Request(
        URL,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=TIMEOUT) as resp:
        rows = json.load(resp)
    if not isinstance(rows, list):
        raise ValueError(f"expected a JSON list, got {type(rows).__name__}")  # noqa: TRY004
    return rows


def _fetch_twice(field: dict, config: dict, fetch) -> list[dict]:
    try:
        return fetch(field, config)
    except Exception:  # noqa: BLE001
        return fetch(field, config)


def snapshot(day: date, config: dict, fetch=fetch_field) -> dict:
    entries, rows, seen = [], [], set()
    for field in config["fields"]:
        entry = {"ra": field["ra"], "dec": field["dec"]}
        entries.append(entry)
        try:
            got = _fetch_twice(field, config, fetch)
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"{type(exc).__name__}: {exc}"
            continue
        entry["rows"] = len(got)
        for row in got:
            if row["r:diaObjectId"] not in seen:
                seen.add(row["r:diaObjectId"])
                rows.append(row)
    return {"header": {"date": day.isoformat(), "fields": entries}, "rows": rows}


def write_snapshot(snap: dict, out_dir: Path = Path("data/snapshots")) -> Path:
    fields = snap["header"]["fields"]
    if not any("rows" in e for e in fields):
        raise RuntimeError(f"no field returned rows: {[e['error'] for e in fields]}")
    data = gzip.compress(json.dumps(snap, separators=(",", ":")).encode(), mtime=0)
    if len(data) > MAX_BYTES:
        raise RuntimeError(f"gzipped snapshot is {len(data) / 1e6:.2f} MB, over the {MAX_BYTES / 1e6:g} MB limit")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{snap['header']['date']}.json.gz"
    path.write_bytes(data)
    return path


if __name__ == "__main__":
    write_snapshot(snapshot(date.today(), load_config()))
