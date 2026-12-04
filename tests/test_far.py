import gzip
import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from alert_monitor.sources import fink

ROOT = Path(__file__).parents[1]
RECORD = struct.Struct("<HBhhHHBBIIBHHHff")
CONESEARCH = json.loads((ROOT / "tests" / "fixtures" / "conesearch.json").read_text())
AT = "2026-11-07T06:00:00Z"


def build(tmp_path, points, hosts=None, objects=None, fields=None):
    (tmp_path / "web").mkdir()
    shutil.copy(ROOT / "web/far.py", tmp_path / "web/far.py")
    (tmp_path / "alert_monitor").mkdir()
    if fields is None:
        shutil.copy(ROOT / "alert_monitor/fields.json", tmp_path / "alert_monitor/fields.json")
    else:
        (tmp_path / "alert_monitor/fields.json").write_text(json.dumps({"fields": fields}))
    (tmp_path / "data/objects").mkdir(parents=True)
    (tmp_path / "data/points.json").write_text(json.dumps(points))
    if hosts:
        (tmp_path / "data/hosts.json").write_text(json.dumps(hosts))
    if objects:
        with gzip.open(tmp_path / "data/objects/2026-11-28.jsonl.gz", "wt") as f:
            for o in objects:
                f.write(json.dumps(o) + "\n")
    subprocess.run([sys.executable, "web/far.py", str(tmp_path / "out")], cwd=tmp_path, check=True)
    meta = json.loads((tmp_path / "out/far.json").read_text())
    raw = gzip.decompress((tmp_path / "out/far.bin.gz").read_bytes())
    return meta, [RECORD.unpack_from(raw, k * RECORD.size) for k in range(len(raw) // RECORD.size)]


POINTS = {"date": "2026-11-28", "labels": ["agn", "moving", "sn", "unknown", "variable"],
          "field": [1, 1], "dx": [0.25, 0.0], "dy": [-0.5, 0.0], "first": [61000.4, 60990.6], "days": [250, 3], "n": [40, 2],
          "fink": [2, None], "alerce": [0, None], "score": [1.0, 0.0], "id": ["313875415113400364", "7"]}


def test_record_round_trip_with_host_and_exact_position(tmp_path):
    hosts = {"id": ["313875415113400364"], "hk": [1], "z": [0], "zlo": [0], "zhi": [0]}
    objects = [{"id": "313875415113400364", "ra": 62.1, "dec": -49.2}]
    meta, recs = build(tmp_path, POINTS, hosts, objects)
    td, f, dx, dy, dw, nobs, codes, sc, lo, hi, hk, _z, _zlo, _zhi, ra, dec = recs[0]
    assert (td, f, dx, dy, dw, nobs, codes >> 4, codes & 15, sc) == (173, 1, 1025, -2050, 250, 40, 1, 2, 255)
    assert (hi << 32 | lo) == 313875415113400364 and hk == 1
    assert abs(ra - 62.1) < 1e-4 and abs(dec + 49.2) < 1e-4
    assert recs[1][6] == (15 << 4) | 15
    assert meta["count"] == 2 and meta["old_sn"] == 1
    assert meta["sn_on_point"][1] == {"field": "EDFS_a", "sn": 1, "on_point": 1}
    assert meta["pair"] == [["sn", "agn", 1]]


def test_position_falls_back_to_the_tangent_plane(tmp_path):
    meta, recs = build(tmp_path, POINTS)
    assert abs(recs[1][14] - 58.9) < 1e-4 and abs(recs[1][15] + 49.32) < 1e-4
    assert meta["exact_positions"] == 0 and meta["hosts"]["matched"] == 0


def test_field_names_come_from_fields_json(tmp_path):
    names = ["A", "B", "C", "D", "E"]
    meta, _ = build(tmp_path, POINTS, fields=[{"name": n, "ra": 10.0 * k, "dec": -5.0 * k} for k, n in enumerate(names)])
    assert [f["name"] for f in meta["fields"]] == names
    assert [r["field"] for r in meta["sn_on_point"]] == names


def test_unnamed_field_fails_the_build(tmp_path):
    with pytest.raises(subprocess.CalledProcessError):
        build(tmp_path, POINTS, fields=[{"ra": 1.0, "dec": 2.0}, {"ra": 61.96, "dec": -48.71}])


def test_fink_cone_gives_tns_far_records(valid):
    rows = [{**r, "r:ra": 58.9, "r:dec": -49.32} for r in next(rows for rows in CONESEARCH.values() if rows)]
    calls = []

    def fetch(field, config):
        calls.append((field, config["radius"]))
        return rows

    got = list(fink.cone(58.9, -49.32, 2, AT, fetch=fetch))
    assert calls == [({"ra": 58.9, "dec": -49.32}, 2)]
    assert [r["id"] for r in got] == [str(row["r:diaObjectId"]) for row in rows]
    for r in got:
        assert r["via"] == "tns"
        valid(r)


def test_fink_cone_empty_answer_gives_nothing():
    assert list(fink.cone(58.9, -49.32, 2, AT, fetch=lambda field, config: [])) == []
