import gzip
import json

from alert_monitor import tns, truth

T_FIRST = "2026-11-30T00:00:00.000Z"
TAIL = "0.05,2026-11-30 05:00:00.000,2026-12-02 12:00:00"


def objects(tmp_path, *coords, name="objects"):
    folder = tmp_path / name
    folder.mkdir()
    lines = [json.dumps({"id": f"o{i}", "ra": ra, "dec": dec, "t_first": T_FIRST}) for i, (ra, dec) in enumerate(coords)]
    (folder / "2026-12-03.jsonl.gz").write_bytes(gzip.compress("\n".join(lines).encode()))
    return folder


def catalogue(tmp_path, *rows):
    out = tmp_path / "objects.csv"
    out.write_text("\n".join([",".join(tns.COLUMNS), *(f"{name},{ra},{dec},{kind},{TAIL}" for name, ra, dec, kind in rows)]) + "\n")
    return out


def test_match_within_two_arcsec(tmp_path):
    found = truth.build(
        objects(tmp_path, (150.0, 2.0), (60.0, -10.0)),
        catalogue(tmp_path, ("2026a", 150.0, 2.0 + 1.5 / 3600, "SN Ia"), ("2026b", 60.0, -10.0 + 2.5 / 3600, "SN II")),
        tmp_path / "truthfirst",
        tmp_path / "bts",
    )
    assert [(r["id"], r["tns"], r["type"], r["sep"]) for r in found] == [("o0", "2026a", "SN Ia", 1.5)]


def test_nearest_row_wins_and_is_shared(tmp_path):
    found = truth.build(
        objects(tmp_path, (150.0, 2.0), (150.0, 2.0 + 0.2 / 3600)),
        catalogue(tmp_path, ("2026far", 150.0, 2.0 - 1.8 / 3600, "SN Ia"), ("2026near", 150.0, 2.0 + 0.5 / 3600, "SN II")),
        tmp_path / "truthfirst",
        tmp_path / "bts",
    )
    assert [(r["id"], r["tns"]) for r in found] == [("o0", "2026near"), ("o1", "2026near")]


def test_match_across_ra_wrap(tmp_path):
    found = truth.build(
        objects(tmp_path, (359.9997, 0.0)),
        catalogue(tmp_path, ("2026w", 0.0001, 0.0, "SN Ia")),
        tmp_path / "truthfirst",
        tmp_path / "bts",
    )
    assert [(r["tns"], r["sep"]) for r in found] == [("2026w", 1.44)]


def test_type_and_days(tmp_path):
    found = truth.build(
        objects(tmp_path, (150.0, 2.0), (60.0, -10.0)),
        catalogue(tmp_path, ("2026a", 150.0, 2.0, "SN Ia"), ("2026b", 60.0, -10.0, "")),
        tmp_path / "truthfirst",
        tmp_path / "bts",
    )
    assert [(r["type"], r["days"]) for r in found] == [("SN Ia", 2.5), ("none", None)]


def test_pull_rows_add_to_field_rows_and_shared_names_count_once(tmp_path):
    fields = objects(tmp_path, (150.0, 2.0))
    pulled = objects(tmp_path, (150.0, 2.0), (60.0, -10.0), name="truthfirst")
    tns_csv = catalogue(tmp_path, ("2026a", 150.0, 2.0, "SN Ia"), ("2026b", 60.0, -10.0, "SN II"))
    assert len(truth.build(fields, tns_csv, tmp_path / "missing", tmp_path / "bts")) == 1
    found = truth.build(fields, tns_csv, pulled, tmp_path / "bts")
    assert [(r["id"], r["tns"], r["from"]) for r in found] == [("o0", "2026a", "fields"), ("o1", "2026b", "pull")]


def test_written_rows_have_fixed_keys(tmp_path):
    out = tmp_path / "truth.json"
    truth.write(
        truth.build(
            objects(tmp_path, (150.0, 2.0)), catalogue(tmp_path, ("2026a", 150.0, 2.0, "")), tmp_path / "truthfirst", tmp_path / "bts"
        ),
        out,
    )
    assert [set(r) for r in json.loads(out.read_text())] == [{"id", "tns", "type", "sep", "days", "from"}]


def test_missing_catalogue_gives_empty(tmp_path):
    assert truth.build(objects(tmp_path, (150.0, 2.0)), tmp_path / "missing.csv", tmp_path / "truthfirst", tmp_path / "bts") == []
