"""Pack the deep-field data the Pages site reads into data/far.bin and data/far.json.

Run by the pages workflow: python3 web/far.py <out dir>. Stdlib only.
far.bin holds one 36-byte little-endian record per object (layout in RECORD); far.json holds the
field list, the summary counts and the caveat figures the page prints.
"""
import gzip
import json
import math
import struct
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = struct.Struct("<HBhhHHBBIIBHHHff")   # td f dx dy dw nobs codes sc idlo idhi hk z zlo zhi ra dec
LAB = ["unknown", "sn", "agn", "variable", "moving"]
NONE = 15
RS = 4100                                      # dx/dy units per degree of tangent-plane offset
MJD0 = 60827                                   # 2025-06-01, day 0 of td
AGEBINS = [0, 7, 15, 30, 60, 100, 150, 200, 300, 400]
NAMES = ["150+01", "EDFS", "ELAIS-S1", "ECDFS"]   # order of alert_monitor/fields.json


def unproject(xi: float, eta: float, ra0: float, dec0: float) -> tuple[float, float]:
    x, y, d0 = math.radians(xi), math.radians(eta), math.radians(dec0)
    den = math.cos(d0) - y * math.sin(d0)
    ra = ra0 + math.degrees(math.atan2(x, den))
    dec = math.degrees(math.atan2(math.sin(d0) + y * math.cos(d0), math.hypot(x, den)))
    return ra % 360, dec


def main(out: Path) -> None:
    pts = json.loads((ROOT / "data/points.json").read_text())
    fields = json.loads((ROOT / "alert_monitor/fields.json").read_text())["fields"]
    hosts_path = ROOT / "data/hosts.json"
    hosts = json.loads(hosts_path.read_text()) if hosts_path.exists() else {"id": [], "hk": [], "z": [], "zlo": [], "zhi": []}
    hk = {i: k for k, i in enumerate(hosts["id"])}
    exact = {}
    days = sorted((ROOT / "data/objects").glob("*.jsonl.gz"))
    if days:
        with gzip.open(days[-1], "rt") as f:
            for line in f:
                r = json.loads(line)
                exact[r["id"]] = (r["ra"], r["dec"])
    code = [LAB.index(l) if l in LAB else 0 for l in pts["labels"]]
    n = len(pts["id"])
    buf = bytearray(RECORD.size * n)
    tmin, tmax = 1 << 16, 0
    pair, age, old = Counter(), defaultdict(Counter), 0
    sn_field = Counter(); sn_point = Counter(); zhist = defaultdict(Counter); kinds = Counter()
    for i in range(n):
        oid = pts["id"][i]
        td = max(0, round(pts["first"][i] - MJD0)); tmin, tmax = min(tmin, td), max(tmax, td)
        fk = NONE if pts["fink"][i] is None else code[pts["fink"][i]]
        al = NONE if pts["alerce"][i] is None else code[pts["alerce"][i]]
        f = pts["field"][i]
        k = hk.get(oid)
        h, z, zlo, zhi = (0, 0, 0, 0) if k is None else (hosts["hk"][k], hosts["z"][k], hosts["zlo"][k], hosts["zhi"][k])
        ra, dec = exact.get(oid) or unproject(pts["dx"][i], pts["dy"][i], fields[f]["ra"], fields[f]["dec"])
        RECORD.pack_into(buf, i * RECORD.size, td, f, round(pts["dx"][i] * RS), round(pts["dy"][i] * RS),
                         min(pts["days"][i], 65535), min(pts["n"][i], 65535), (fk << 4) | al,
                         round((pts["score"][i] or 0) * 255), int(oid) & 0xFFFFFFFF, int(oid) >> 32, h, z, zlo, zhi, ra, dec)
        fkn = "none" if fk == NONE else LAB[fk]
        if fkn == "sn":
            sn_field[f] += 1
            sn_point[f] += h == 1
            old += pts["days"][i] >= 200
        if fk != NONE and al != NONE:
            pair[(LAB[fk], LAB[al])] += 1
        b = 0
        while b < 8 and pts["days"][i] >= AGEBINS[b + 1]:
            b += 1
        age[b][fkn] += 1
        kinds[h] += 1
        if h >= 2:
            zhist[fkn][min(int(z / 100), 19)] += 1   # 0.1-wide bins, last bin 1.9+
    meta = {
        "date": pts["date"], "t0": "2025-06-01", "tmin": tmin, "tmax": tmax, "count": n, "old_sn": old,
        "record": 36, "rs": RS, "labels": LAB,
        "fields": [{"name": NAMES[i], "ra": f["ra"], "dec": f["dec"]} for i, f in enumerate(fields)],
        "agebins": AGEBINS, "age": {str(b): dict(c) for b, c in age.items()},
        "pair": [[a, b, v] for (a, b), v in pair.items()],
        "hosts": {"source": hosts.get("source", ""), "matched": sum(v for k, v in kinds.items() if k), "point": kinds[1],
                  "photo": kinds[2], "spec": kinds[3]},
        "sn_on_point": [{"field": NAMES[f], "sn": sn_field[f], "on_point": sn_point[f]} for f in range(len(fields))],
        "zhist": {k: [c[b] for b in range(20)] for k, c in zhist.items()},
        "exact_positions": len(exact),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "far.bin.gz").write_bytes(gzip.compress(bytes(buf), 9, mtime=0))
    (out / "far.json").write_text(json.dumps(meta, separators=(",", ":")))
    print(f"far.bin {len(buf)} bytes, {n} objects, {len(exact)} exact positions, {meta['hosts']['matched']} hosts")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site/data")
