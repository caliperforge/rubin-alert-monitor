import gzip
import json

from alert_monitor import scores, tns

T1, T2 = "2026-12-01T00:00:00", "2026-12-02T00:00:00"
NONE = {"n": 0, "right": None, "unknown": None}
NO_SN = {"sn_n": 0, "thrown_away_n": 0, "thrown_away": None}


def label(broker, coarse, at=T1, raw=None):
    return {"broker": broker, "label": coarse, "raw": raw or coarse, "score": None, "at": at}


ROWS = [
    ("o0", "SN Ia", 3.9, [label("fink", "sn"), label("fink", "unknown", T2), label("alerce", "sn"), label("lasair", "nuclear")]),
    ("o1", "SN II", 7.5, [label("fink", "sn", T2), label("fink", "unknown"), label("alerce", "nuclear")]),
    ("o2", "AGN", 45.0, [label("fink", "agn"), label("alerce", "agn"), label("lasair", "unknown")]),
    ("o3", "CV", 250.0, [label("fink", "variable"), label("alerce", "sn")]),
    ("o4", "TDE", 3.0, [label("fink", "sn"), label("alerce", "sn"), label("lasair", "sn")]),
    ("o5", "none", 3.0, [label("fink", "sn"), label("alerce", "sn"), label("lasair", "sn")]),
]


def day(folder, rows):
    folder.mkdir()
    lines = [json.dumps({"id": i, "days_watched": d, "labels": ls}) for i, _, d, ls in rows]
    (folder / "2026-12-03.jsonl.gz").write_bytes(gzip.compress("\n".join(lines).encode()))
    return folder


def fixture(tmp_path, rows=ROWS, pulled=(), surveys=()):
    truth_json = tmp_path / "truth.json"
    truth_json.write_text(
        json.dumps(
            [
                {"id": i, "tns": "2026x", "type": t, "sep": 0.1, "days": 1.0, "from": source}
                for source, rs in (("fields", rows), ("pull", pulled))
                for i, t, _, _ in rs
            ]
            + [
                {"id": i, "from": source, "name": "ZTF26x", "sep": 0.1, "truth": {"class": c, "source": s, "redshift": None}, "disagree": False}
                for i, source, s, c in surveys
            ]
        )
    )
    tns_csv = tmp_path / "objects.csv"
    tns_csv.write_text(
        ",".join(tns.COLUMNS) + "\n2026a,1,2,SN Ia,,2026-11-30,2026-12-02 12:00:00\n2026b,1,2,,,2026-11-29,2026-11-30 01:00:00\n"
    )
    return scores.build(truth_json, day(tmp_path / "objects", rows), tns_csv, day(tmp_path / "truthfirst", pulled))


def test_shares_per_bucket_match_hand_count(tmp_path):
    assert fixture(tmp_path)["brokers"] == {
        "fink": {
            "0-7": {"n": 2, "right": 0.5, "unknown": 0.5},
            "8-30": NONE,
            "31-100": {"n": 1, "right": 1.0, "unknown": 0.0},
            "101-200": NONE,
            ">200": {"n": 1, "right": 1.0, "unknown": 0.0},
        },
        "alerce": {
            "0-7": {"n": 2, "right": 0.5, "unknown": 0.0},
            "8-30": NONE,
            "31-100": {"n": 1, "right": 1.0, "unknown": 0.0},
            "101-200": NONE,
            ">200": {"n": 1, "right": 0.0, "unknown": 0.0},
        },
        "lasair": {
            "0-7": {"n": 1, "right": 0.0, "unknown": 0.0},
            "8-30": NONE,
            "31-100": {"n": 1, "right": 0.0, "unknown": 1.0},
            "101-200": NONE,
            ">200": NONE,
        },
        "antares": dict.fromkeys(("0-7", "8-30", "31-100", "101-200", ">200"), NONE),
        "pittgoogle": dict.fromkeys(("0-7", "8-30", "31-100", "101-200", ">200"), NONE),
    }


def test_unmapped_tns_class_is_left_out_and_counted(tmp_path):
    assert fixture(tmp_path)["left_out"] == {"TDE": 1}


def test_thrown_away_share_of_sn_truths_matches_hand_count(tmp_path):
    rows = [
        ("s0", "SN Ia", 3.0, [label("fink", "moving", raw="is_sso"), label("alerce", "unknown", raw="bogus")]),
        ("s1", "SN II", 5.0, [label("alerce", "unknown", raw="bogus"), label("alerce", "sn", T2, raw="SN")]),
        ("s2", "SN Ic", 10.0, [label("alerce", "moving", raw="asteroid")]),
        ("s3", "SN IIn", 50.0, [label("fink", "sn", raw="11"), label("alerce", "sn", raw="SN")]),
        ("a0", "AGN", 2.0, [label("fink", "moving", raw="is_sso"), label("alerce", "unknown", raw="bogus")]),
    ]
    assert fixture(tmp_path, rows)["thrown_away"] == {
        "fink": {
            "0-7": {"sn_n": 1, "thrown_away_n": 1, "thrown_away": 1.0},
            "8-30": NO_SN,
            "31-100": {"sn_n": 1, "thrown_away_n": 0, "thrown_away": 0.0},
            "101-200": NO_SN,
            ">200": NO_SN,
        },
        "alerce": {
            "0-7": {"sn_n": 2, "thrown_away_n": 1, "thrown_away": 0.5},
            "8-30": {"sn_n": 1, "thrown_away_n": 1, "thrown_away": 1.0},
            "31-100": {"sn_n": 1, "thrown_away_n": 0, "thrown_away": 0.0},
            "101-200": NO_SN,
            ">200": NO_SN,
        },
        "lasair": dict.fromkeys(("0-7", "8-30", "31-100", "101-200", ">200"), NO_SN),
        "antares": dict.fromkeys(("0-7", "8-30", "31-100", "101-200", ">200"), NO_SN),
        "pittgoogle": dict.fromkeys(("0-7", "8-30", "31-100", "101-200", ">200"), NO_SN),
    }


def test_truth_counts_fields_and_pull(tmp_path):
    pulled = [("p0", "SN Ia", 150.0, [label("antares", "sn")]), ("p1", "none", 3.0, [label("antares", "sn")])]
    surveys = [("o0", "fields", "bts", "SN II"), ("p0", "pull", "bts", "AGN"), ("o2", "fields", "zlions", "SN Ia")]
    scored = fixture(tmp_path, pulled=pulled, surveys=surveys)
    assert scored["truth"] == {"n": 6, "fields": 5, "pull": 1, "bts": 2, "zlions": 1}
    assert scored["brokers"]["antares"]["101-200"] == {"n": 1, "right": 1.0, "unknown": 0.0}
    assert scored["brokers"]["fink"]["0-7"] == {"n": 2, "right": 0.5, "unknown": 0.5}
    assert scored["brokers"]["fink"]["31-100"] == {"n": 1, "right": 1.0, "unknown": 0.0}


def test_written_file_has_fixed_fields(tmp_path):
    out = tmp_path / "scores.json"
    scores.write(fixture(tmp_path), out)
    written = json.loads(out.read_text())
    assert set(written) == {"date", "tns_date", "left_out", "brokers", "thrown_away", "truth"}
    assert (written["date"], written["tns_date"]) == ("2026-12-03", "2026-12-02")
    assert {b: [list(v) for v in buckets.values()] for b, buckets in written["brokers"].items()} == {
        b: [["n", "right", "unknown"]] * 5 for b in ("fink", "alerce", "lasair", "antares", "pittgoogle")
    }
    assert [list(buckets) for buckets in written["brokers"].values()] == [["0-7", "8-30", "31-100", "101-200", ">200"]] * 5
