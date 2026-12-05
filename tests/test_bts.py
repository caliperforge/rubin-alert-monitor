import io
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

import astropy.units as u

from alert_monitor import bts, ingest, merge, truth
from tests.test_truth import catalogue, objects

FIXTURES = Path(__file__).parent / "fixtures"
BTS = "https://sites.astro.caltech.edu/ztf/bts/explorer.php?format=csv&subsample=all"
ZLIONS = "https://sites.astro.caltech.edu/LIONS/data/lions_sample_InRbn.csv"
BODIES = {BTS: (FIXTURES / "bts.csv").read_bytes(), ZLIONS: (FIXTURES / "zlions.csv").read_bytes()}


def test_download_writes_both_caches(monkeypatch, tmp_path):
    calls = []

    def urlopen(req, timeout):
        calls.append((req.full_url, timeout))
        return io.BytesIO(BODIES[req.full_url])

    monkeypatch.setattr(bts, "urlopen", urlopen)
    bts.download(tmp_path / "bts")
    assert calls == [(BTS, ingest.TIMEOUT), (ZLIONS, ingest.TIMEOUT)]
    assert (tmp_path / "bts" / "bts.csv").read_bytes() == BODIES[BTS]
    assert (tmp_path / "bts" / "zlions.csv").read_bytes() == BODIES[ZLIONS]


def test_http_error_keeps_that_cache(monkeypatch, tmp_path, capsys):
    def urlopen(req, timeout):
        if req.full_url == BTS:
            raise HTTPError(req.full_url, 503, "down", Message(), None)
        return io.BytesIO(BODIES[req.full_url])

    monkeypatch.setattr(bts, "urlopen", urlopen)
    (tmp_path / "bts.csv").write_bytes(b"kept")
    bts.download(tmp_path)
    assert (tmp_path / "bts.csv").read_bytes() == b"kept"
    assert (tmp_path / "zlions.csv").read_bytes() == BODIES[ZLIONS]
    assert capsys.readouterr().err == f"bts: {BTS} HTTP 503\n"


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
