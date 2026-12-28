import io
import json
import os
import shutil
import subprocess
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError

import astropy.units as u

from alert_monitor import bts, ingest, merge, truth
from tests.test_truth import catalogue, objects

FIXTURES = Path(__file__).parent / "fixtures"
BTS = "https://sites.astro.caltech.edu/ztf/bts/explorer.php?format=csv&subsample=all"
ZLIONS = "https://sites.astro.caltech.edu/LIONS/data/lions_sample_InRbn.csv"
AGENT = "caliperforge rubin-alert-monitor (https://github.com/caliperforge/rubin-alert-monitor)"
BODIES = {BTS: (FIXTURES / "bts.csv").read_bytes(), ZLIONS: (FIXTURES / "zlions.csv").read_bytes()}
NO_TYPE = BODIES[BTS].replace(b",type,", b",kind,")


def serve(monkeypatch, bts_body):
    monkeypatch.setattr(bts, "urlopen", lambda req, timeout: io.BytesIO({**BODIES, BTS: bts_body}[req.full_url]))


def fail_bts(monkeypatch, *errors):
    calls, left = [], list(errors)

    def urlopen(req, timeout):
        calls.append(req.full_url)
        if req.full_url == BTS and left:
            raise left.pop(0)
        return io.BytesIO(BODIES[req.full_url])

    monkeypatch.setattr(bts, "urlopen", urlopen)
    return calls


def test_download_writes_both_caches(monkeypatch, tmp_path):
    calls = []

    def urlopen(req, timeout):
        calls.append((req.full_url, req.get_header("User-agent"), timeout))
        return io.BytesIO(BODIES[req.full_url])

    monkeypatch.setattr(bts, "urlopen", urlopen)
    bts.download(tmp_path / "bts")
    assert calls == [(BTS, AGENT, ingest.TIMEOUT), (ZLIONS, AGENT, ingest.TIMEOUT)]
    assert (tmp_path / "bts" / "bts.csv").read_bytes() == BODIES[BTS]
    assert (tmp_path / "bts" / "zlions.csv").read_bytes() == BODIES[ZLIONS]


def test_http_error_keeps_that_cache(monkeypatch, tmp_path, capsys):
    calls = fail_bts(monkeypatch, *[HTTPError(BTS, 503, "down", Message(), None)] * 2)
    (tmp_path / "bts.csv").write_bytes(b"kept")
    bts.download(tmp_path)
    assert calls == [BTS, ZLIONS]
    assert (tmp_path / "bts.csv").read_bytes() == b"kept"
    assert (tmp_path / "zlions.csv").read_bytes() == BODIES[ZLIONS]
    assert capsys.readouterr().err == f"bts: {BTS} HTTP 503\n"


def test_timeout_twice_keeps_that_cache_and_names_its_commit_date(monkeypatch, tmp_path, capsys):
    (tmp_path / "bts.csv").write_bytes(b"kept")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "bts.csv"], check=True)
    subprocess.run([*git, "commit", "-qm", "kept"], check=True, env={**os.environ, "GIT_COMMITTER_DATE": "2026-12-10T12:00:00Z"})
    calls = fail_bts(monkeypatch, URLError("timed out"), URLError("timed out"))
    bts.download(tmp_path)
    assert calls == [BTS, BTS, ZLIONS]
    assert (tmp_path / "bts.csv").read_bytes() == b"kept"
    assert (tmp_path / "zlions.csv").read_bytes() == BODIES[ZLIONS]
    assert capsys.readouterr().err == f"bts: {BTS} <urlopen error timed out>; kept bts.csv committed 2026-12-10\n"
    shutil.rmtree(tmp_path / ".git")
    fail_bts(monkeypatch, URLError("timed out"), URLError("timed out"))
    bts.download(tmp_path)
    assert capsys.readouterr().err == f"bts: {BTS} <urlopen error timed out>; kept bts.csv committed never\n"


def test_timeout_then_body_writes_that_cache(monkeypatch, tmp_path, capsys):
    calls = fail_bts(monkeypatch, TimeoutError())
    bts.download(tmp_path)
    assert calls == [BTS, BTS, ZLIONS]
    assert (tmp_path / "bts.csv").read_bytes() == BODIES[BTS]
    assert capsys.readouterr().err == ""


def test_sexagesimal_and_decimal_positions_parse():
    found = bts.rows("bts", FIXTURES / "bts.csv")
    assert [(r["name"], r["class"], r["redshift"]) for r in found] == [
        ("ZTF26aaaaaab", "SN Ia", 0.031),
        ("ZTF26aaaaaac", "SN II", None),
        ("ZTF26aaaaaae", "SN Ic", None),
    ]
    expected = merge._coords([{"ra": 186.60896, "dec": 8.39370}, {"ra": 187.70777, "dec": 8.27394}])
    assert (merge._coords(found[:2]).separation(expected) < 0.1 * u.arcsec).all()


def test_survey_rows_follow_tns_rows_and_flag_disagreement(tmp_path):
    found = truth.build(
        objects(tmp_path, (186.60896, 8.39370), (187.70777, 8.27394), (150.0, 2.0), (60.0, -10.0)),
        catalogue(tmp_path, ("2026x", 187.70777, 8.27394, "SN Ia")),
        tmp_path / "truthfirst",
        FIXTURES,
    )
    assert found[0] == {"id": "o1", "tns": "2026x", "type": "SN Ia", "sep": 0.0, "days": 2.5, "from": "fields"}
    assert [set(r) for r in found[1:]] == [{"id", "from", "name", "sep", "truth", "disagree"}] * 3
    assert [(r["id"], r["from"], r["truth"], r["disagree"]) for r in found[1:]] == [
        ("o0", "fields", {"class": "SN Ia", "source": "bts", "redshift": 0.031}, False),
        ("o1", "fields", {"class": "SN II", "source": "bts", "redshift": None}, True),
        ("o0", "fields", {"class": "SN II", "source": "zlions", "redshift": 0.0145}, False),
    ]


def test_html_body_is_refused_and_cache_kept(monkeypatch, tmp_path, capsys):
    serve(monkeypatch, b"<!DOCTYPE html>\n<html>...</html>")
    (tmp_path / "bts.csv").write_bytes(b"kept")
    bts.download(tmp_path)
    assert (tmp_path / "bts.csv").read_bytes() == b"kept"
    assert (tmp_path / "zlions.csv").read_bytes() == BODIES[ZLIONS]
    assert capsys.readouterr().err == "bts: bts header missing ZTFID, RA, Dec, type, redshift\n"


def test_blank_first_line_is_stripped_and_read(monkeypatch, tmp_path, capsys):
    serve(monkeypatch, b"\r\n" + BODIES[BTS])
    bts.download(tmp_path)
    assert (tmp_path / "bts.csv").read_bytes() == BODIES[BTS]
    assert [r["name"] for r in bts.rows("bts", tmp_path / "bts.csv")] == ["ZTF26aaaaaab", "ZTF26aaaaaac", "ZTF26aaaaaae"]
    assert capsys.readouterr().err == ""


def test_body_missing_type_is_refused_and_cache_kept(monkeypatch, tmp_path, capsys):
    serve(monkeypatch, NO_TYPE)
    (tmp_path / "bts.csv").write_bytes(b"kept")
    bts.download(tmp_path)
    assert (tmp_path / "bts.csv").read_bytes() == b"kept"
    assert capsys.readouterr().err == "bts: bts header missing type\n"


def test_rows_on_cache_missing_a_column_is_empty(tmp_path, capsys):
    (tmp_path / "bts.csv").write_bytes(NO_TYPE)
    assert bts.rows("bts", tmp_path / "bts.csv") == []
    assert capsys.readouterr().err == "bts: bts header missing type\n"


def test_build_keeps_tns_and_zlions_when_bts_cache_is_bad(tmp_path):
    surveys = tmp_path / "surveys"
    surveys.mkdir()
    (surveys / "bts.csv").write_bytes(NO_TYPE)
    (surveys / "zlions.csv").write_bytes(BODIES[ZLIONS])
    found = truth.build(
        objects(tmp_path, (186.60896, 8.39370), (187.70777, 8.27394)),
        catalogue(tmp_path, ("2026x", 187.70777, 8.27394, "SN Ia")),
        tmp_path / "truthfirst",
        surveys,
    )
    assert [(r["id"], r.get("tns"), r.get("truth")) for r in found] == [
        ("o1", "2026x", None),
        ("o0", None, {"class": "SN II", "source": "zlions", "redshift": 0.0145}),
    ]


def test_refusal_recorded_in_existing_day_header(monkeypatch, tmp_path):
    day = {"date": "2026-12-06", "brokers": {"fink": {"rows": 1}}}
    header = tmp_path / "2026-12-06.header.json"
    header.write_text(json.dumps(day))
    serve(monkeypatch, BODIES[BTS])
    bts.download(tmp_path / "bts", header)
    assert json.loads(header.read_text()) == day
    serve(monkeypatch, NO_TYPE)
    bts.download(tmp_path / "bts", None)
    assert json.loads(header.read_text()) == day
    bts.download(tmp_path / "bts", tmp_path / "absent.header.json")
    assert not (tmp_path / "absent.header.json").exists()
    bts.download(tmp_path / "bts", header)
    assert json.loads(header.read_text()) == {**day, "truth_skipped": {"bts": "header missing type"}}

    def urlopen(req, timeout):
        if req.full_url == BTS:
            raise HTTPError(req.full_url, 503, "down", Message(), None)
        return io.BytesIO(BODIES[req.full_url])

    monkeypatch.setattr(bts, "urlopen", urlopen)
    header.write_text(json.dumps(day))
    bts.download(tmp_path / "bts", header)
    assert json.loads(header.read_text()) == {**day, "truth_skipped": {"bts": "HTTP 503"}}

    fail_bts(monkeypatch, URLError("timed out"), URLError("timed out"))
    header.write_text(json.dumps(day))
    bts.download(tmp_path / "bts", header)
    assert json.loads(header.read_text()) == {**day, "truth_skipped": {"bts": "unreachable"}}
