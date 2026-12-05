import csv
import sys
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
OUT = Path("data/bts")
COLUMNS = {"bts": ("ZTFID", "RA", "Dec", "type", "redshift"), "zlions": ("ztf_name", "ra", "dec", "classification", "redshift")}


def download(out: Path = OUT) -> None:
    for source, url in URLS.items():
        try:
            with urlopen(Request(url), timeout=ingest.TIMEOUT) as resp:
                body = resp.read()
        except HTTPError as exc:
            print(f"bts: {url} HTTP {exc.code}", file=sys.stderr)
            continue
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{source}.csv").write_bytes(body)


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
        for row in csv.DictReader(f):
            if row[cls].strip():
                deg_ra, deg_dec = _degrees(row[ra], row[dec])
                found.append({"name": row[name], "ra": deg_ra, "dec": deg_dec, "class": row[cls], "redshift": _redshift(row[z])})
    return found


if __name__ == "__main__":
    download()
