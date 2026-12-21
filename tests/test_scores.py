import gzip
import json

from alert_monitor import scores, tns

T1, T2 = "2026-12-01T00:00:00", "2026-12-02T00:00:00"
NONE = {"n": 0, "sn_recall": None, "unknown": None}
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


def day(folder, rows, n_obs=None):
    folder.mkdir()
    lines = [json.dumps({"id": i, "n_obs": (n_obs or {}).get(i, 1), "days_watched": d, "labels": ls}) for i, _, d, ls in rows]
    (folder / "2026-12-03.jsonl.gz").write_bytes(gzip.compress("\n".join(lines).encode()))
    return folder


def fixture(tmp_path, rows=ROWS, pulled=(), surveys=()):
    truth_json = tmp_path / "truth.json"
    truth_json.write_text(
        json.dumps(
            [
                {"id": i, "tns": f"2026{i}", "type": t, "sep": 0.1, "days": 1.0, "from": source}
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
    scored = fixture(tmp_path)
    assert scored["brokers"] == {
        "fink": {
            "0-7": {"n": 2, "sn_recall": 0.5, "unknown": 0.5},
            "8-30": NONE,
            "31-100": {"n": 1, "sn_recall": None, "unknown": 0.0},
            "101-200": NONE,
            ">200": {"n": 1, "sn_recall": None, "unknown": 0.0},
        },
        "alerce": {
            "0-7": {"n": 2, "sn_recall": 0.5, "unknown": 0.0},
            "8-30": NONE,
            "31-100": {"n": 1, "sn_recall": None, "unknown": 0.0},
            "101-200": NONE,
            ">200": {"n": 1, "sn_recall": None, "unknown": 0.0},
        },
        "lasair": {
            "0-7": {"n": 1, "sn_recall": 0.0, "unknown": 0.0},
            "8-30": NONE,
            "31-100": {"n": 1, "sn_recall": None, "unknown": 1.0},
            "101-200": NONE,
            ">200": NONE,
        },
    }
    assert scored["totals"] == {
        "fink": {"n": 4, "sn_recall": 0.5, "unknown": 0.25},
        "alerce": {"n": 4, "sn_recall": 0.5, "unknown": 0.0},
        "lasair": {"n": 2, "sn_recall": 0.0, "unknown": 0.5},
    }


def test_three_ids_of_one_object_count_once_per_broker(tmp_path):
    rows = [
        ("r0", "SN Ia", 3.0, [label("fink", "sn"), label("alerce", "sn"), label("lasair", "sn")]),
        ("r1", "SN Ia", 50.0, [label("fink", "unknown"), label("alerce", "sn")]),
        ("r2", "SN Ia", 150.0, [label("fink", "variable"), label("alerce", "nuclear")]),
    ]
    truth_json = tmp_path / "truth.json"
    truth_json.write_text(
        json.dumps(
            [
                {"id": i, "tns": "2026abc", "type": "SN Ia", "sep": sep, "days": 1.0, "from": "fields"}
                for i, sep in (("r0", 0.1), ("r1", 0.8), ("r2", 0.3), ("r2", 0.3))
            ]
        )
    )
    objects = day(tmp_path / "objects", rows, {"r0": 5, "r1": 9, "r2": 9})
    scored = scores.build(truth_json, objects, tmp_path / "objects.csv", day(tmp_path / "truthfirst", []))
    assert scored["totals"] == {
        "fink": {"n": 1, "sn_recall": 0.0, "unknown": 0.0},
        "alerce": {"n": 1, "sn_recall": 0.0, "unknown": 0.0},
        "lasair": {"n": 1, "sn_recall": 1.0, "unknown": 0.0},
    }
    assert {b: sum(s["n"] for s in buckets.values()) for b, buckets in scored["brokers"].items()} == dict.fromkeys(scores.SCORED, 1)
    assert scored["brokers"]["alerce"]["101-200"]["n"] == scored["brokers"]["lasair"]["0-7"]["n"] == 1
    assert (scored["truth"]["n"], scored["truth"]["objects"]) == (4, 1)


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
    }


def test_truth_counts_fields_and_pull(tmp_path):
    pulled = [("p0", "SN Ia", 150.0, [label("antares", "sn"), label("fink", "sn")]), ("p1", "none", 3.0, [label("antares", "sn")])]
    surveys = [("o0", "fields", "bts", "SN II"), ("p0", "pull", "bts", "AGN"), ("o2", "fields", "zlions", "SN Ia")]
    scored = fixture(tmp_path, pulled=pulled, surveys=surveys)
    assert scored["truth"] == {"n": 6, "objects": 6, "fields": 5, "pull": 1, "bts": 2, "zlions": 1}
    assert scored["brokers"]["fink"]["101-200"] == {"n": 1, "sn_recall": 1.0, "unknown": 0.0}
    assert scored["brokers"]["fink"]["0-7"] == {"n": 2, "sn_recall": 0.5, "unknown": 0.5}
    assert scored["brokers"]["fink"]["31-100"] == {"n": 1, "sn_recall": None, "unknown": 0.0}
    assert list(scored["brokers"]) == list(scored["thrown_away"]) == list(scored["totals"]) == list(scores.SCORED)


def test_written_file_has_fixed_fields(tmp_path):
    out = tmp_path / "scores.json"
    scores.write(fixture(tmp_path), out)
    written = json.loads(out.read_text())
    assert set(written) == {"date", "tns_date", "left_out", "brokers", "thrown_away", "totals", "truth"}
    assert (written["date"], written["tns_date"]) == ("2026-12-03", "2026-12-02")
    assert {b: [list(v) for v in buckets.values()] for b, buckets in written["brokers"].items()} == {
        b: [["n", "sn_recall", "unknown"]] * 5 for b in ("fink", "alerce", "lasair")
    }
    assert {b: list(v) for b, v in written["totals"].items()} == {b: ["n", "sn_recall", "unknown"] for b in ("fink", "alerce", "lasair")}
    assert [list(buckets) for buckets in written["brokers"].values()] == [["0-7", "8-30", "31-100", "101-200", ">200"]] * 3
    assert '"right"' not in out.read_text()
