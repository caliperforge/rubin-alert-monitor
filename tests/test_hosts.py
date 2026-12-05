import gzip
import json
import subprocess
from pathlib import Path

import pytest
from astropy.coordinates import SkyCoord
from astropy.table import Table

from alert_monitor import hosts, ingest

ROOT = Path(__file__).parents[1]
CAT = Table.read(ROOT / "tests" / "fixtures" / "hosts_sweep.csv", format="ascii.csv")
DEC = 0.85


def at(*ras: float) -> list:
    return hosts.match(SkyCoord(ra=list(ras), dec=[DEC] * len(ras), unit="deg"), CAT)


def test_extended_source_within_three_half_light_radii_is_host():
    assert at(150.00) == [(2, 231, 228, 237)]


def test_one_arcsec_floor_on_host_radius():
    assert at(150.07) == [(2, 900, 800, 1000)]


def test_refusals():
    assert at(150.01, 150.02, 150.03, 150.04) == [None, None, None, None]


def test_psf_within_one_arcsec_is_point_source():
    assert at(150.05) == [(1, 0, 0, 0)]


def test_spec_z_wins_over_photo_z():
    assert at(150.06) == [(3, 51, 51, 51)]


def held() -> dict:
    return {"source": "old", "kinds": hosts.KINDS, "id": ["7", "8"], "hk": [2, 1], "z": [500, 0], "zlo": [400, 0], "zhi": [600, 0]}


def test_held_id_kept_and_its_field_not_loaded():
    loaded = []

    def load(f: int) -> Table:
        loaded.append(f)
        return CAT

    out = hosts.update(held(), ["7", "1", "8"], [0, 0, 1], {"7": (150.06, DEC), "1": (150.00, DEC)}, load)
    assert loaded == [0]
    assert out["id"] == ["7", "8", "1"]
    assert [out[k] for k in ("hk", "z", "zlo", "zhi")] == [[2, 1, 2], [500, 0, 231], [400, 0, 228], [600, 0, 237]]


def test_box_names():
    # DR10 sweep files are 5 x 5 degree boxes, as listed on the NERSC portal (e.g. sweep-000m005-005p000.fits).
    assert hosts.boxes({"ra": 150.66, "dec": 0.85}, 1.0) == [
        "145m005-150p000",
        "145p000-150p005",
        "150m005-155p000",
        "150p000-155p005",
    ]
    assert hosts.boxes({"ra": 9.45, "dec": -44.0}, 0.5) == ["005m045-010m040", "010m045-015m040"]


def test_output_in_page_shape(tmp_path):
    out = tmp_path / "hosts.json"
    hosts.write(hosts.update(held(), ["1", "2"], [0, 0], {"1": (150.00, DEC), "2": (150.01, DEC)}, lambda f: CAT), out)
    h = json.loads(out.read_text())
    assert list(h) == ["source", "kinds", "id", "hk", "z", "zlo", "zhi"]
    assert h["source"] == hosts.SOURCE
    assert h["kinds"] == {"1": "on a point source", "2": "photometric host", "3": "spectroscopic host"}
    assert h["id"] == ["7", "8", "1"]
    assert {len(h[k]) for k in ("id", "hk", "z", "zlo", "zhi")} == {3}


def checked(ras: list[float], fink: list[int | None], fields: list[int] | None = None, load=lambda f: CAT) -> dict:
    ids = [f"o{k}" for k in range(len(ras))]
    fields = fields or [0] * len(ras)
    positions = {i: (ra, DEC) for i, ra in zip(ids, ras)}
    built = hosts.update(held(), ids, fields, positions, lambda f: CAT)
    points = {"date": "2026-11-28", "labels": ["sn", "variable"], "id": ids, "field": fields, "fink": fink}
    return hosts.check(built, points, positions, load)


def test_check_exact_spec_photo_match():
    out = checked([150.08], [0])
    assert out["fields"][0]["photoz"] == out["total"]["photoz"] == {"n": 1, "median": 0.0, "outliers": 0.0, "covered": 1.0}


def test_check_outlier_not_covered_and_refusals():
    assert checked([150.09], [0])["total"]["photoz"] == {"n": 1, "median": 0.2727, "outliers": 1.0, "covered": 0.0}
    assert checked([150.09, 150.06, 150.00], [0, 0, 0])["total"]["photoz"]["n"] == 2
    no_pz = CAT.copy()
    no_pz["Z_PHOT_MEDIAN"][no_pz["RA"] == 150.06] = -99
    assert checked([150.09, 150.06, 150.00], [0, 0, 0], load=lambda f: no_pz)["total"]["photoz"]["n"] == 1


def test_check_hk_counts_per_fink_label():
    out = checked([150.05, 150.00, 150.08, 150.01, 150.08, 150.05], [0, 1, 0, 1, None, 0], [0, 0, 0, 0, 0, 1])
    assert out["fields"][0]["fink"] == {"sn": {"1": 1, "2": 0, "3": 1, "none": 0}, "variable": {"1": 0, "2": 1, "3": 0, "none": 1}}
    assert out["fields"][1]["fink"] == {"sn": {"1": 1, "2": 0, "3": 0, "none": 0}}
    assert out["total"]["fink"] == {"sn": {"1": 2, "2": 0, "3": 1, "none": 0}, "variable": {"1": 0, "2": 1, "3": 0, "none": 1}}
    assert out["fields"][0]["photoz"]["n"] == 2
    assert out["fields"][2:] == [{"photoz": {"n": 0, "median": None, "outliers": None, "covered": None}, "fink": {}}] * 6


def test_main_check_leaves_hosts_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    hosts.OBJECTS.mkdir(parents=True)
    positions = {"1": (150.08, DEC), "2": (150.00, DEC)}
    hosts.write(hosts.update(held(), ["1"], [0], positions, lambda f: CAT))
    before = hosts.OUT.read_bytes()
    hosts.POINTS.write_text(json.dumps({"date": "2026-11-28", "labels": ["sn"], "id": ["1", "2"], "field": [0, 0], "fink": [0, 0]}))
    day = "\n".join(json.dumps({"id": i, "ra": ra, "dec": dec}) for i, (ra, dec) in positions.items())
    (hosts.OBJECTS / "2026-11-28.jsonl.gz").write_bytes(gzip.compress(day.encode()))
    cache = tmp_path / "cache"
    cache.mkdir()
    CAT.write(cache / "150.1083_2.2336.parquet", format="parquet")
    hosts.main(["--check", "--fields-cache", str(cache)])
    assert hosts.OUT.read_bytes() == before
    assert json.loads(hosts.CHECK.read_text())["total"] == {
        "photoz": {"n": 1, "median": 0.0, "outliers": 0.0, "covered": 1.0},
        "fink": {"sn": {"1": 0, "2": 0, "3": 1, "none": 1}},
    }
    hosts.main(["--fields-cache", str(cache)])
    assert json.loads(hosts.OUT.read_text())["id"] == ["7", "8", "1", "2"]


FIELDS = ingest.load_config()["fields"]


def recorded(monkeypatch) -> list:
    calls = []
    monkeypatch.setattr(hosts.subprocess, "run", lambda cmd, check: calls.append(cmd))
    return calls


def test_empty_cache_downloads_the_eight_parquets_once(tmp_path, monkeypatch):
    calls = recorded(monkeypatch)
    cache = tmp_path / "hosts"
    hosts.restore(cache, "hosts-cache-v1", FIELDS)
    names = [
        "150.1083_2.2336.parquet",
        "58.9_-49.32.parquet",
        "9.45_-44.025.parquet",
        "52.9792_-28.1167.parquet",
        "63.6_-47.6.parquet",
        "35.575_-4.8167.parquet",
        "187.4446_8.0006.parquet",
        "320.0_15.0.parquet",
    ]
    assert [hosts.parquet(f) for f in FIELDS] == names
    assert calls == [["gh", "release", "download", "hosts-cache-v1", "--dir", str(cache),
                      *[a for n in names for a in ("--pattern", n)]]]
    assert cache.is_dir()


def test_full_cache_downloads_nothing(tmp_path, monkeypatch):
    calls = recorded(monkeypatch)
    for f in FIELDS:
        (tmp_path / hosts.parquet(f)).write_bytes(b"")
    hosts.restore(tmp_path, "hosts-cache-v1", FIELDS)
    assert calls == []


def test_failed_download_stops_in_one_line_and_leaves_hosts_json(tmp_path, monkeypatch):
    def fail(cmd, check):
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(hosts.subprocess, "run", fail)
    monkeypatch.chdir(tmp_path)
    hosts.OUT.parent.mkdir()
    hosts.write(held())
    before = hosts.OUT.read_bytes()
    with pytest.raises(SystemExit) as stop:
        hosts.main(["--fields-cache", str(tmp_path / "empty"), "--cache-release", "hosts-cache-v1"])
    assert str(stop.value) == "hosts: gh release download hosts-cache-v1 failed"
    assert hosts.OUT.read_bytes() == before


def built(monkeypatch, tmp_path) -> list:
    calls = []
    monkeypatch.setattr(hosts, "catalogue", lambda *a: calls.append(a))
    monkeypatch.chdir(tmp_path)
    return calls


def test_build_writes_one_field_without_reading_points(tmp_path, monkeypatch):
    calls = built(monkeypatch, tmp_path)
    hosts.main(["--fields-cache", str(tmp_path / "hosts"), "--build", "7"])
    assert calls == [(FIELDS[7], 1.0, tmp_path / "hosts")]


def test_build_out_of_range_is_refused(tmp_path, monkeypatch):
    calls = built(monkeypatch, tmp_path)
    with pytest.raises(SystemExit) as stop:
        hosts.main(["--fields-cache", str(tmp_path / "hosts"), "--build", "8"])
    assert stop.value.code == 2
    assert calls == []
