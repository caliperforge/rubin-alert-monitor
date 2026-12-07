import csv
import gzip
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import astropy.units as u
import numpy as np
from astropy.coordinates import AltAz, EarthLocation, SkyCoord, get_sun
from astropy.time import Time

from alert_monitor import tns
from alert_monitor.merge import MATCH

OBJECTS = Path("data/objects")
TRUTHFIRST = Path("data/truthfirst")
HOSTS = Path("data/hosts.json")
OUT = Path("data/picks")
FAINTEST = 20.5
OLDEST = 14
KEEP = 15
RARE = {"nuclear"}
HOST = {3: "host spec-z", 2: "host photo-z"}
SITES = {
    name: EarthLocation.from_geodetic(lon * u.deg, lat * u.deg, height * u.m)
    for name, (lon, lat, height) in {
        "Cerro Pachón": (-70.7494, -30.2444, 2650),
        "La Silla": (-70.7380, -29.2563, 2400),
        "Sutherland": (20.8107, -32.3783, 1798),
        "Siding Spring": (149.0644, -31.2733, 1164),
    }.items()
}
LOWEST = 30
DARK = -18
NIGHT = np.linspace(0, 24, 145) * u.hour


def _day(path: Path) -> list[dict]:
    return [json.loads(line) for line in gzip.decompress(path.read_bytes()).decode().splitlines()]


def _match(records: list[dict], rows: list[dict]) -> list[dict | None]:
    if not records or not rows:
        return [None] * len(records)
    catalogue = SkyCoord(ra=[float(r["ra"]) for r in rows], dec=[float(r["dec"]) for r in rows], unit="deg")
    coords = SkyCoord(ra=[r["ra"] for r in records], dec=[r["dec"] for r in records], unit="deg")
    idx, sep2d, _ = coords.match_to_catalog_sky(catalogue)
    return [rows[i] if sep < MATCH else None for i, sep in zip(idx, sep2d)]


def up(records: list[dict], at: str) -> list[dict[str, float]]:
    if not records:
        return []
    times = Time(at[:19], format="isot", scale="utc") + NIGHT
    coords = SkyCoord(ra=[[r["ra"]] for r in records], dec=[[r["dec"]] for r in records], unit="deg")
    sun = get_sun(times)
    hours: list[dict[str, float]] = [{} for _ in records]
    for name, site in SITES.items():
        frame = AltAz(obstime=times, location=site)
        dark = sun.transform_to(frame).frame.alt.deg < DARK
        for h, k in zip(hours, ((coords.transform_to(frame).frame.alt.deg > LOWEST) & dark).sum(axis=1)):
            if k >= 6:
                h[name] = round(int(k) / 6, 1)
    return hours


def reason(record: dict, hosts: dict[str, tuple[int, int]]) -> str:
    labels = record["labels"]
    parts = []
    if record["contested"]:
        parts.append("brokers disagree: " + "/".join(sorted({label["label"] for label in labels})))
    parts += [
        f"ALeRCE: {label['raw']}"
        for label in labels
        if label["broker"] == "alerce" and label["raw"] in ("nuclear", "off-nuclear")
    ]
    hk, z = hosts.get(record["id"], (1, 0))
    if hk in HOST:
        parts.append(f"{HOST[hk]} {z / 1000:.3f}")
    parts += [
        f"rare class: {label['broker']} {label['raw']}"
        for label in labels
        if label["broker"] != "alerce" and label["label"] in RARE
    ]
    return "; ".join(parts) or "no broker flag"


def run(
    at: str, objects: Path = OBJECTS, truthfirst: Path = TRUTHFIRST, tns_csv: Path = tns.OUT, hosts: Path = HOSTS,
    out: Path = OUT,
) -> Path:
    days = sorted(objects.glob("*.jsonl.gz"))
    if not days:
        raise FileNotFoundError(f"no *.jsonl.gz in {objects}")
    records = _day(days[-1])
    taken = {r["id"] for r in records}
    for day in sorted(truthfirst.glob("*.jsonl.gz"))[-1:]:
        records += [r for r in _day(day) if r["id"] not in taken]
    with tns_csv.open(newline="") as f:
        typed = [row for row in csv.DictReader(f) if row["type"]]
    h = json.loads(hosts.read_text())
    host = dict(zip(h["id"], zip(h["hk"], h["z"])))
    now = datetime.fromisoformat(at)
    removed = dict.fromkeys(("classified", "faint", "old", "not_up"), 0)
    kept = []
    for r, row in zip(records, _match(records, typed)):
        mag = (r.get("latest") or {}).get("mag")
        age = (now - datetime.fromisoformat(r["t_first"])).total_seconds() / 86400
        if row is not None:
            removed["classified"] += 1
        elif mag is None or mag > FAINTEST:
            removed["faint"] += 1
        elif age > OLDEST:
            removed["old"] += 1
        else:
            kept.append((mag, age, r))
    sites = up([r for _, _, r in kept], at)
    removed["not_up"] = sites.count({})
    ranked = sorted(((*k, s) for k, s in zip(kept, sites) if s), key=lambda k: k[:2])
    picks = [
        {
            "id": r["id"], "ra": r["ra"], "dec": r["dec"], "mag": round(mag, 2), "band": r["latest"]["band"],
            "age_days": round(age, 1), "sites": s, "reason": reason(r, host),
        }
        for mag, age, r, s in ranked[:KEEP]
    ]
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{at[:10]}.json"
    path.write_text(json.dumps({"date": at[:10], "candidates": len(records), "removed": removed, "picks": picks}))
    return path


def score(at: str, out: Path = OUT, tns_csv: Path = tns.OUT) -> Path:
    cutoff = datetime.fromisoformat(at).date() - timedelta(days=30)
    picks = [
        {"date": path.stem, "id": p["id"], "ra": p["ra"], "dec": p["dec"]}
        for path in sorted(out.glob("????-??-??.json"))
        if date.fromisoformat(path.stem) < cutoff
        for p in json.loads(path.read_text())["picks"]
    ]
    with tns_csv.open(newline="") as f:
        typed = [row for row in csv.DictReader(f) if row["type"]]
    for p, row in zip(picks, _match(picks, typed)):
        if row is not None:
            p |= {"tns": row["name"], "class": row["type"]}
    path = out / "scored.json"
    path.write_text(json.dumps({"date": at[:10], "picks": picks}))
    return path


def main() -> None:
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    run(at)
    score(at)


if __name__ == "__main__":
    main()
