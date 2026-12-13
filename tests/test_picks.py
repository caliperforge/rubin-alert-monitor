import gzip
import json
from pathlib import Path

import pytest
from astropy.utils import iers

from alert_monitor import picks

FIX = Path(__file__).parent / "fixtures" / "picks"
AT = "2026-12-07T11:00:00Z"


@pytest.fixture(autouse=True)
def offline():
    with iers.conf.set_temp("auto_download", False), iers.conf.set_temp("auto_max_age", None):
        yield


def lay(folder: Path, date: str, text: str) -> None:
    folder.mkdir(exist_ok=True)
    (folder / f"{date}.jsonl.gz").write_bytes(gzip.compress(text.encode()))


def run(tmp_path, at=AT, truthfirst=True, tns_csv=FIX / "objects.csv") -> dict:
    objects, tf = tmp_path / "objects", tmp_path / "truthfirst"
    lay(objects, "2026-12-06", "")
    lay(objects, "2026-12-07", (FIX / "objects.jsonl").read_text())
    tf.mkdir()
    if truthfirst:
        lay(tf, "2026-12-07", (FIX / "truthfirst.jsonl").read_text())
    path = picks.run(at, objects, tf, tns_csv, FIX / "hosts.json", tmp_path / "picks")
    assert path == tmp_path / "picks" / f"{at[:10]}.json"
    return json.loads(path.read_text())


def ids(out: dict) -> list[str]:
    return [p["id"] for p in out["picks"]]


def test_classified_within_2_arcsec_is_removed(tmp_path):
    out = run(tmp_path)
    assert out["removed"]["classified"] == 1
    assert "c01" not in ids(out)
    assert "p06" in ids(out)


def test_faint_no_latest_and_null_mag_are_removed_and_20_5_passes(tmp_path):
    out = run(tmp_path)
    assert out["removed"]["faint"] == 3
    assert out["candidates"] - sum(out["removed"].values()) == 18


def test_older_than_14_days_is_removed_and_14_passes(tmp_path):
    out = run(tmp_path)
    assert out["removed"]["old"] == 1
    assert "o01" not in ids(out)


def test_ranked_by_mag_then_youth_and_capped_at_15(tmp_path):
    out = run(tmp_path)
    assert (out["date"], out["candidates"]) == ("2026-12-07", 24)
    assert ids(out) == [
        "p01", "p02", "p03", "p05", "p04", "p06", "p07", "p08", "p09", "p10", "t01", "p11", "p12", "p13", "p14",
    ]
    p01 = out["picks"][0]
    assert {k: v for k, v in p01.items() if k != "sites"} == {
        "id": "p01", "ra": 10.0, "dec": -5.0, "mag": 18.0, "band": "g", "age_days": 2.0,
        "reason": "brokers disagree: agn/sn",
    }
    assert p01["sites"].keys() == picks.SITES.keys() and min(p01["sites"].values()) >= 1


def test_north_of_every_site_is_removed_not_up(tmp_path):
    out = run(tmp_path)
    assert out["removed"]["not_up"] == 1
    assert "n01" not in ids(out)


def test_south_pole_is_up_all_night_from_three_sites_not_la_silla():
    [sites] = picks.up([{"ra": 0.0, "dec": -90.0}], AT)
    assert sites.keys() == {"Cerro Pachón", "Sutherland", "Siding Spring"}
    assert sites["Cerro Pachón"] == pytest.approx(6.8, abs=0.2)
    assert sites["Sutherland"] == pytest.approx(6.5, abs=0.2)


def test_no_truthfirst_day_adds_nothing(tmp_path):
    assert run(tmp_path, truthfirst=False)["candidates"] == 23


def test_no_objects_day_raises(tmp_path):
    with pytest.raises(FileNotFoundError, match="jsonl.gz"):
        picks.run(AT, tmp_path, tmp_path, FIX / "objects.csv", FIX / "hosts.json", tmp_path / "picks")


def test_tns_with_no_rows_classifies_nothing(tmp_path):
    header = tmp_path / "tns.csv"
    header.write_text((FIX / "objects.csv").read_text().splitlines()[0] + "\n")
    out = run(tmp_path, tns_csv=header)
    assert out["removed"]["classified"] == 0
    assert "c01" in ids(out)


def test_empty_newest_objects_day_writes_zero_counts(tmp_path):
    lay(tmp_path / "objects", "2026-12-07", "")
    (tmp_path / "truthfirst").mkdir()
    path = picks.run(
        AT, tmp_path / "objects", tmp_path / "truthfirst", FIX / "objects.csv", FIX / "hosts.json", tmp_path / "picks"
    )
    assert json.loads(path.read_text()) == {
        "date": "2026-12-07", "candidates": 0, "removed": {"classified": 0, "faint": 0, "old": 0, "not_up": 0},
        "picks": [],
    }


def test_reason_parts_in_order(tmp_path):
    reasons = {p["id"]: p["reason"] for p in run(tmp_path)["picks"]}
    assert reasons["p02"] == "ALeRCE: nuclear; host spec-z 0.042; rare class: lasair NT"
    assert reasons["p03"] == "brokers disagree: nuclear/sn; host photo-z 0.315; rare class: lasair NT"
    assert reasons["p06"] == "ALeRCE: off-nuclear"
    assert reasons["p04"] == reasons["p05"] == "no broker flag"


def test_nothing_passes_still_writes_counts(tmp_path):
    out = run(tmp_path, "2027-01-01T00:00:00Z")
    assert out == {
        "date": "2027-01-01", "candidates": 24, "removed": {"classified": 1, "faint": 3, "old": 20, "not_up": 0},
        "picks": [],
    }


def test_scored_marks_classified_picks_older_than_30_days(tmp_path):
    folder = tmp_path / "picks"
    folder.mkdir()
    typed, untyped = {"id": "a", "ra": 150.0, "dec": 2.0}, {"id": "b", "ra": 15.0, "dec": -5.0}
    (folder / "2026-11-06.json").write_text(json.dumps({"picks": [typed, untyped]}))
    (folder / "2026-11-08.json").write_text(json.dumps({"picks": [{**typed, "id": "c"}]}))
    tns_csv = tmp_path / "tns.csv"
    header = (FIX / "objects.csv").read_text().splitlines()[0]
    tns_csv.write_text(f"{header}\n2026xyz,150.0002,2.0,SN II,,,,,\n2026xza,15.0,-5.0,,,,,,\n")
    path = picks.score(AT, folder, tns_csv)
    assert path == folder / "scored.json"
    assert json.loads(path.read_text()) == {
        "date": "2026-12-07",
        "picks": [
            {"date": "2026-11-06", "id": "a", "ra": 150.0, "dec": 2.0, "tns": "2026xyz", "class": "SN II"},
            {"date": "2026-11-06", "id": "b", "ra": 15.0, "dec": -5.0},
        ],
    }


def test_scored_with_no_old_picks_is_empty(tmp_path):
    folder = tmp_path / "picks"
    folder.mkdir()
    (folder / "2026-12-07.json").write_text(json.dumps({"picks": [{"id": "a", "ra": 150.0, "dec": 2.0}]}))
    (folder / "scored.json").write_text(json.dumps({"date": "2026-10-01", "picks": []}))
    path = picks.score(AT, folder, FIX / "objects.csv")
    assert json.loads(path.read_text()) == {"date": "2026-12-07", "picks": []}
