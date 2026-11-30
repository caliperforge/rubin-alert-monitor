import json
from pathlib import Path

from astropy.coordinates import SkyCoord
from astropy.table import Table

from alert_monitor import hosts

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
