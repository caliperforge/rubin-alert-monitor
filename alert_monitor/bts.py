import csv
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import astropy.units as u
from astropy.coordinates import SkyCoord

from alert_monitor import ingest

URLS = {
    "bts": "https://sites.astro.caltech.edu/ztf/bts/explorer.php?format=csv&subsample=all",
    "zlions": "https://sites.astro.caltech.edu/LIONS/data/lions_sample_InRbn.csv",
}
AGENT = "caliperforge rubin-alert-monitor (https://github.com/caliperforge/rubin-alert-monitor)"
OUT = Path("data/bts")
COLUMNS = {"bts": ("ZTFID", "RA", "Dec", "type", "redshift"), "zlions": ("ztf_name", "ra", "dec", "classification", "redshift")}
HEADERS = Path("data/objects")


def _missing(source: str, names: Sequence[str]) -> list[str]:
    return [name for name in COLUMNS[source] if name not in names]


def download(out: Path = OUT, header: Path | None = None) -> None:
    skipped = {}
    for source, url in URLS.items():
        try:
            body = ingest.read_twice(urlopen, Request(url, headers={"User-Agent": AGENT}))
        except HTTPError as exc:
            print(f"bts: {url} HTTP {exc.code}", file=sys.stderr)
            skipped[source] = f"HTTP {exc.code}"
            continue
        except OSError as exc:
            skipped[source] = "unreachable"
            print(f"bts: {url} {exc}; kept {source}.csv committed {ingest.committed(out / f'{source}.csv')}", file=sys.stderr)
            continue
        body = body.lstrip(b"\r\n")
        if missing := _missing(source, next(csv.reader(body.decode(errors="replace").splitlines()[:1]), [])):
            skipped[source] = f"header missing {', '.join(missing)}"
            print(f"bts: {source} {skipped[source]}", file=sys.stderr)
            continue
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{source}.csv").write_bytes(body)
    if header and header.exists() and skipped:
        header.write_text(json.dumps({**json.loads(header.read_text()), "truth_skipped": skipped}))


def _degrees(ra: str, dec: str) -> tuple[float, float]:
    if ":" not in ra:
        return float(ra), float(dec)
    coord = SkyCoord(ra, dec, unit=(u.hourangle, u.deg))
    return float(coord.ra.deg), float(coord.dec.deg)  # pyright: ignore[reportArgumentType, reportOptionalMemberAccess]


def _redshift(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def rows(source: str, path: Path) -> list[dict]:
    name, ra, dec, cls, z = COLUMNS[source]
    found = []
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        if missing := _missing(source, reader.fieldnames or []):
            print(f"bts: {source} header missing {', '.join(missing)}", file=sys.stderr)
            return []
        for row in reader:
            if row[cls].strip():
                deg_ra, deg_dec = _degrees(row[ra], row[dec])
                found.append({"name": row[name], "ra": deg_ra, "dec": deg_dec, "class": row[cls], "redshift": _redshift(row[z])})
    return found


if __name__ == "__main__":
    download(header=HEADERS / f"{datetime.now(UTC):%Y-%m-%d}.header.json")
