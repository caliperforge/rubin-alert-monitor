import io
import zipfile
from datetime import date
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from alert_monitor import ingest, tns

ROOT = Path(__file__).parents[1]
DELTA = (ROOT / "tests" / "fixtures" / "tns_delta.csv").read_text()
URL = "https://www.wis-tns.org/sites/default/files/tns_public_objects/"
MARKER = 'tns_marker{"tns_id":0,"type":"guest","name":"caliperforge rubin-alert-monitor"}'
HEADER = "name,ra,dec,type,redshift,discoverydate,lastmodified,reporting_group,source_group"
OLD = "name,ra,dec,type,redshift,discoverydate,lastmodified"
KEPT = "2025aaa,10.0,-5.0,SN II,0.02,2025-01-01 00:00:00.000,2025-02-01 00:00:00"
ABC = "2026abc,150.1187,2.2054,SN Ia,0.051,2026-11-30 05:00:00.000,2026-12-02 10:00:00,ALeRCE,ZTF"
XYZ = "2026xyz,53.1203,-28.0941,,,2026-12-01 07:12:00.000,2026-12-01 09:00:00,Rubin,Rubin"
SEED = f"{OLD}\n{KEPT}\n2026abc,150.1,2.2,,,2026-11-30 05:00:00.000,2026-11-30 06:00:00\n".encode()


def zipped(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("tns_public_objects.csv", text)
    return buf.getvalue()


@pytest.fixture
def seen(monkeypatch):
    calls = []

    def urlopen(req, timeout):
        calls.append((req.full_url, req.get_header("User-agent"), timeout))
        return io.BytesIO(zipped(DELTA))

    monkeypatch.setattr(tns, "urlopen", urlopen)
    return calls


def test_full_list_when_missing(tmp_path, seen):
    out = tmp_path / "tns" / "objects.csv"
    tns.update(out)
    assert seen == [(URL + "tns_public_objects.csv.zip", MARKER, ingest.TIMEOUT)]
    assert out.read_text().splitlines() == [HEADER, ABC, XYZ]


def test_delta_replaces_one_row_and_adds_one(tmp_path, seen):
    out = tmp_path / "objects.csv"
    out.write_bytes(SEED)
    assert tns.update(out, today=date(2026, 12, 2)) == 0
    assert seen == [(URL + "tns_public_objects_20261201.csv.zip", MARKER, ingest.TIMEOUT)]
    assert out.read_text().splitlines() == [HEADER, f"{KEPT},,", ABC, XYZ]


def test_list_older_than_two_days_fetches_full_file(tmp_path, seen):
    out = tmp_path / "objects.csv"
    out.write_bytes(SEED)
    tns.update(out, today=date(2026, 12, 3))
    assert seen == [(URL + "tns_public_objects.csv.zip", MARKER, ingest.TIMEOUT)]
    assert out.read_text().splitlines() == [HEADER, f"{KEPT},,", ABC, XYZ]


def test_fetch_keeps_extra_columns(seen):
    plain = tns.fetch("tns_public_objects.csv.zip")
    extra = tns.fetch("tns_public_objects.csv.zip", [*tns.COLUMNS, "internal_names"])
    assert plain and extra
    assert list(plain[0]) == tns.COLUMNS
    assert [r["internal_names"] for r in extra] == ["LSST-1", "ZTF26aaa"]


@pytest.mark.parametrize("code", [403, 404])
def test_http_error_keeps_file(monkeypatch, tmp_path, capsys, code):
    body = "<html>" + "x" * 300
    hdrs = Message()
    hdrs["Server"] = "cloudflare"
    hdrs["Retry-After"] = "3600"

    def urlopen(req, timeout):
        raise HTTPError(req.full_url, code, "refused", hdrs, io.BytesIO(body.encode()))

    monkeypatch.setattr(tns, "urlopen", urlopen)
    out = tmp_path / "objects.csv"
    out.write_bytes(SEED)
    assert tns.update(out, today=date(2026, 12, 2)) == 0
    assert out.read_bytes() == SEED
    assert capsys.readouterr().err == (
        f"tns: {URL}tns_public_objects_20261201.csv.zip HTTP {code} server=cloudflare retry-after=3600: {body[:200]}\n"
    )


@pytest.mark.parametrize(
    "smoke, code, stale", [(None, 1, ""), ("1", 0, "tns: list is stale, newest lastmodified 2026-11-30\n")]
)
def test_refused_fetch_on_stale_list_fails_outside_smoke(monkeypatch, tmp_path, capsys, smoke, code, stale):
    def urlopen(req, timeout):
        raise HTTPError(req.full_url, 403, "refused", Message(), None)

    if smoke:
        monkeypatch.setenv("ALERT_MONITOR_SMOKE", smoke)
    else:
        monkeypatch.delenv("ALERT_MONITOR_SMOKE", raising=False)
    monkeypatch.setattr(tns, "urlopen", urlopen)
    out = tmp_path / "objects.csv"
    out.write_bytes(SEED)
    assert tns.update(out, today=date(2026, 12, 4)) == code
    assert out.read_bytes() == SEED
    assert capsys.readouterr().err == f"tns: {URL}tns_public_objects.csv.zip HTTP 403 server=None retry-after=None: \n{stale}"


def test_timeout_twice_keeps_file(monkeypatch, tmp_path, capsys):
    calls = []

    def urlopen(req, timeout):
        calls.append(req.full_url)
        raise URLError("timed out")

    monkeypatch.setattr(tns, "urlopen", urlopen)
    out = tmp_path / "objects.csv"
    out.write_bytes(SEED)
    tns.update(out, today=date(2026, 12, 3))
    assert out.read_bytes() == SEED
    assert len(calls) == 2
    assert capsys.readouterr().err == f"tns: {URL}tns_public_objects.csv.zip <urlopen error timed out>\n"
