import argparse
import gzip
import json
import math
import subprocess
from collections.abc import Callable
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.coordinates import SkyCoord
from astropy.table import Table, hstack, vstack

from alert_monitor import ingest

OBJECTS = Path("data/objects")
POINTS = Path("data/points.json")
OUT = Path("data/hosts.json")
CHECK = Path("data/hosts_check.json")
SWEEP = "https://portal.nersc.gov/cfs/cosmo/data/legacysurvey/dr10/south/sweep/10.1/"
PZ = "https://portal.nersc.gov/cfs/cosmo/data/legacysurvey/dr10/south/sweep/10.1-photo-z/"
COLUMNS = ["RA", "DEC", "TYPE", "SHAPE_R", "Z_SPEC", "Z_PHOT_MEDIAN", "Z_PHOT_L68", "Z_PHOT_U68"]
KINDS = {"1": "on a point source", "2": "photometric host", "3": "spectroscopic host"}
SOURCE = "DESI Legacy Surveys DR10.1 south host match; z values are x1000"
MATCH = 8.0
Host = tuple[int, int, int, int]


def extent(field: dict, radius: float) -> tuple[float, float]:
    r = radius + MATCH / 3600
    return r, r / math.cos(math.radians(abs(field["dec"]) + r))


def name(ra: int, dec: int) -> str:
    return f"{ra % 360:03d}{'m' if dec < 0 else 'p'}{abs(dec):03d}"


def boxes(field: dict, radius: float) -> list[str]:
    r, half = extent(field, radius)
    # DR10 sweeps are 5 x 5 degree boxes: sweep-000m005-005p000.fits
    ras = range(math.floor((field["ra"] - half) / 5), math.floor((field["ra"] + half) / 5) + 1)
    decs = range(math.floor((field["dec"] - r) / 5), math.floor((field["dec"] + r) / 5) + 1)
    return sorted(f"{name(a * 5, d * 5)}-{name(a * 5 + 5, d * 5 + 5)}" for a in ras for d in decs)


def fetch(url: str, path: Path) -> Path:
    if not path.exists():
        part = path.with_suffix(".part")
        # The sweeps are 0.3-2.6 GB each and the NERSC portal drops long transfers; curl resumes the .part file.
        subprocess.run(["curl", "-fsSL", "--retry", "10", "--retry-all-errors", "--retry-delay", "5",
                        "-C", "-", "-o", str(part), url + path.name], check=True)
        part.rename(path)
    return path


def parquet(field: dict) -> str:
    return f"{field['ra']}_{field['dec']}.parquet"


def restore(cache: Path, tag: str, fields: list[dict]) -> None:
    if cache.exists() and any(cache.iterdir()):
        return
    cache.mkdir(parents=True, exist_ok=True)
    patterns = [a for f in fields for a in ("--pattern", parquet(f))]
    try:
        subprocess.run(["gh", "release", "download", tag, "--dir", str(cache), *patterns], check=True)
    except subprocess.CalledProcessError:
        raise SystemExit(f"hosts: gh release download {tag} failed")


def catalogue(field: dict, radius: float, cache: Path) -> Table:
    out = cache / parquet(field)
    if out.exists():
        return Table.read(out, format="parquet")
    cache.mkdir(parents=True, exist_ok=True)
    parts = []
    for box in boxes(field, radius):
        sweep = Table.read(fetch(SWEEP, cache / f"sweep-{box}.fits"), format="fits", character_as_bytes=False)
        pz = Table.read(fetch(PZ, cache / f"sweep-{box}-pz.fits"), format="fits", character_as_bytes=False)
        if any((sweep[k] != pz[k]).any() for k in ("RELEASE", "BRICKID", "OBJID")):
            raise ValueError(f"sweep-{box}-pz.fits is not row-matched to sweep-{box}.fits")
        parts.append(hstack([sweep[COLUMNS[:4]], pz[COLUMNS[4:]]]))
    cat = vstack(parts)
    r, half = extent(field, radius)
    dra = (cat["RA"] - field["ra"] + 180) % 360 - 180
    cat = cat[(cat["TYPE"] != "DUP") & (abs(cat["DEC"] - field["dec"]) <= r) & (abs(dra) <= half)]
    cat.write(out, format="parquet")
    return cat


def host(row) -> Host | None:
    if row["TYPE"] == "PSF":
        return 1, 0, 0, 0
    if row["Z_SPEC"] > 0:
        s = round(float(row["Z_SPEC"]) * 1000)
        return 3, s, s, s
    if row["Z_PHOT_MEDIAN"] < 0:
        return None
    z, lo, hi = (round(float(row[k]) * 1000) for k in COLUMNS[5:])
    return 2, z, lo, hi


def nearest(coords: SkyCoord, cat: Table) -> list[int | None]:
    sources = SkyCoord(ra=cat["RA"], dec=cat["DEC"], unit="deg")
    obj, src, sep, _ = sources.search_around_sky(coords, MATCH * u.arcsec)
    arcsec = np.asarray(sep.arcsec)
    kind = np.asarray(cat["TYPE"])[src]
    limit = np.where(kind == "PSF", 1.0, np.clip(3 * np.asarray(cat["SHAPE_R"])[src], 1, MATCH))
    near = (kind != "DUP") & (arcsec <= limit)
    found: dict[int, int] = {}
    for i in np.argsort(arcsec[near], kind="stable"):
        found.setdefault(int(obj[near][i]), int(src[near][i]))
    return [found.get(i) for i in range(len(coords))]


def match(coords: SkyCoord, cat: Table) -> list[Host | None]:
    return [None if j is None else host(cat[j]) for j in nearest(coords, cat)]


def photoz(pairs: list[list[float]]) -> dict:
    if not pairs:
        return {"n": 0, "median": None, "outliers": None, "covered": None}
    zs, zp, lo, hi = np.array(pairs).T
    dz = np.abs(zp - zs) / (1 + zs)
    return {
        "n": len(pairs),
        "median": round(float(np.median(dz)), 4),
        "outliers": round(float(np.mean(dz > 0.15)), 4),
        "covered": round(float(np.mean((lo <= zs) & (zs <= hi))), 4),
    }


def check(
    hosts: dict,
    points: dict,
    positions: dict[str, tuple[float, float]],
    load: Callable[[int], Table],
) -> dict:
    hk = dict(zip(hosts["id"], hosts["hk"]))
    n = len(ingest.load_config()["fields"])
    fink: list[dict[str, dict[str, int]]] = [{} for _ in range(n)]
    spec: dict[int, list[str]] = {}
    for i, f, k in zip(points["id"], points["field"], points["fink"]):
        if k is not None:
            counts = fink[f].setdefault(points["labels"][k], dict.fromkeys(("1", "2", "3", "none"), 0))
            counts[str(hk[i]) if i in hk else "none"] += 1
        if hk.get(i) == 3:
            spec.setdefault(f, []).append(i)
    pairs: list[list[list[float]]] = [[] for _ in range(n)]
    for f, ids in spec.items():
        cat = load(f)
        coords = SkyCoord(ra=[positions[i][0] for i in ids], dec=[positions[i][1] for i in ids], unit="deg")
        rows = [j for j in nearest(coords, cat) if j is not None]
        z = np.column_stack([np.asarray(cat[k], dtype=float)[rows] for k in COLUMNS[4:]])
        pairs[f] = z[z[:, 1] >= 0].tolist()
    total: dict[str, dict[str, int]] = {}
    for counts in fink:
        for label, c in counts.items():
            t = total.setdefault(label, dict.fromkeys(c, 0))
            for key, v in c.items():
                t[key] += v
    return {
        "date": points["date"],
        "fields": [{"photoz": photoz(p), "fink": c} for p, c in zip(pairs, fink)],
        "total": {"photoz": photoz([p for ps in pairs for p in ps]), "fink": total},
    }


def update(
    hosts: dict,
    ids: list[str],
    fields: list[int],
    positions: dict[str, tuple[float, float]],
    load: Callable[[int], Table],
) -> dict:
    out = {"source": SOURCE, "kinds": KINDS} | {k: list(hosts[k]) for k in ("id", "hk", "z", "zlo", "zhi")}
    held = set(hosts["id"])
    todo: dict[int, list[str]] = {}
    for i, f in zip(ids, fields):
        if i not in held:
            held.add(i)
            todo.setdefault(f, []).append(i)
    for f, new in todo.items():
        coords = SkyCoord(ra=[positions[i][0] for i in new], dec=[positions[i][1] for i in new], unit="deg")
        for i, m in zip(new, match(coords, load(f))):
            if m:
                out["id"].append(i)
                for k, v in zip(("hk", "z", "zlo", "zhi"), m):
                    out[k].append(v)
    return out


def write(hosts: dict, out: Path = OUT) -> None:
    out.write_text(json.dumps(hosts, separators=(",", ":")))


def main(argv: list[str] | None = None) -> None:
    config = ingest.load_config()
    parser = argparse.ArgumentParser()
    parser.add_argument("--fields-cache", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--cache-release")
    parser.add_argument("--build", type=int, choices=range(len(config["fields"])))
    args = parser.parse_args(argv)
    if args.build is not None:
        catalogue(config["fields"][args.build], config["radius"] / 3600, args.fields_cache)
        return
    if args.cache_release:
        restore(args.fields_cache, args.cache_release, config["fields"])
    points = json.loads(POINTS.read_text())
    day = gzip.decompress((OBJECTS / f"{points['date']}.jsonl.gz").read_bytes()).decode()
    positions = {r["id"]: (r["ra"], r["dec"]) for r in map(json.loads, day.splitlines())}
    radius = config["radius"] / 3600
    hosts = json.loads(OUT.read_text())

    def load(f: int) -> Table:
        return catalogue(config["fields"][f], radius, args.fields_cache)

    if args.check:
        CHECK.write_text(json.dumps(check(hosts, points, positions, load), separators=(",", ":")))
    else:
        write(update(hosts, points["id"], points["field"], positions, load))


if __name__ == "__main__":
    main()
