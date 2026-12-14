import json
from pathlib import Path

import pytest
from jsonschema import ValidationError

from alert_monitor import record

ROOT = Path(__file__).parents[1]
SNAP = json.loads((ROOT / "tests" / "fixtures" / "labels_snapshot.json").read_text())
ROWS = {r["r:diaObjectId"]: {**r, "r:ra": 150.6612, "r:dec": 0.8503} for r in SNAP["rows"]}
AT = "2026-10-18T06:00:00Z"
FIRST, LAST = "2026-10-06T23:59:23.000Z", "2026-10-16T23:59:23.000Z"
ALERCE = {
    "oid": "ZTF26abcdxyz", "meanra": 150.6612, "meandec": 0.8503, "firstmjd": 61320.0, "lastmjd": 61330.0,
    "n_det": 3, "class_name": "SN", "probability": 0.9,
}
LASAIR = {
    "diaObjectId": 170028, "ra": 150.6612, "decl": 0.8503, "firstDiaSourceMjdTai": 61320.0,
    "lastDiaSourceMjdTai": 61330.0, "nDiaSources": 3, "classification": "NT",
}


def far(source, id, label, raw, score, n_obs=3, t_first=FIRST, days_watched=10.0):
    return {
        "schema_version": 0, "id": id, "lane": "far", "source": source, "ra": 150.6612, "dec": 0.8503,
        "t_first": t_first, "t_last": LAST, "n_obs": n_obs, "days_watched": days_watched,
        "labels": [{"broker": source, "label": label, "raw": raw, "score": score, "at": AT}],
    }


def test_from_fink():
    assert record.from_fink(ROWS[1], AT) == far("fink", "1", "sn", "11", 0.875)


def test_from_fink_sso_is_moving_keeps_code():
    assert record.from_fink({**ROWS[1], "f:is_sso": True}, AT) == far("fink", "1", "moving", "11", 0.875)


def test_from_fink_null_first_detection():
    assert record.from_fink(ROWS[12], AT) == far("fink", "12", "sn", "11", 0.75, 15, LAST, 0.0)


V11_2 = {"r:templateInstrument": "DECam", "r:mixedInstruments": False, "r:templateVersion": 0, "r:reliability": 0.93}


def test_from_fink_carries_v11_2_fields(valid):
    got = record.from_fink({**ROWS[1], **V11_2}, AT)
    assert got == {
        **far("fink", "1", "sn", "11", 0.875),
        "template_instrument": "DECam", "mixed_instruments": False, "template_version": 0, "reliability": 0.93,
    }
    valid(got)


def test_from_fink_reliability_above_one_is_refused(valid):
    with pytest.raises(ValidationError):
        valid(record.from_fink({**ROWS[1], **V11_2, "r:reliability": 1.5}, AT))


def test_from_fink_string_template_version_is_refused(valid):
    with pytest.raises(ValidationError, match="'v1' is not of type 'integer', 'null'"):
        valid(record.from_fink({**ROWS[1], **V11_2, "r:templateVersion": "v1"}, AT))


def test_from_fink_null_template_version_is_accepted(valid):
    valid(record.from_fink({**ROWS[1], **V11_2, "r:templateVersion": None}, AT))


NANS = ["nan", "NaN", float("nan")]
ANTARES = next(locus for locus in json.loads((ROOT / "tests" / "fixtures" / "antares_loci.json").read_text())
               if locus["locus_id"] == "ANT2026hokgddwwj7ce")


def with_newest(**props):
    newest = max(ANTARES["alerts"], key=lambda a: a["mjd"])
    alerts = [{**a, "properties": {**a["properties"], **props}} if a is newest else a for a in ANTARES["alerts"]]
    return {**ANTARES, "alerts": alerts}


@pytest.mark.parametrize("nan", NANS)
@pytest.mark.parametrize(("theirs", "ours"), record.FINK_KEYS.items())
def test_from_fink_nan_is_null(valid, theirs, ours, nan):
    got = record.from_fink({**ROWS[1], **V11_2, theirs: nan}, AT)
    assert got[ours] is None
    valid(got)


@pytest.mark.parametrize("nan", NANS)
@pytest.mark.parametrize(("theirs", "ours"), record.ANTARES_KEYS.items())
def test_from_antares_nan_is_null(valid, theirs, ours, nan):
    got = record.from_antares(with_newest(**{theirs: nan}), AT)
    assert got[ours] is None
    valid(got)


def test_carried_values_pass_through():
    values = {"template_instrument": "", "mixed_instruments": True, "template_version": "v11", "reliability": 0.93}
    theirs = [{t: values[o] for t, o in keys.items()} for keys in (record.FINK_KEYS, record.ANTARES_KEYS)]
    for got in record.from_fink({**ROWS[1], **theirs[0]}, AT), record.from_antares(with_newest(**theirs[1]), AT):
        assert {k: got[k] for k in values} == values


def test_from_alerce():
    assert record.from_alerce(ALERCE, AT) == far("alerce", "ZTF26abcdxyz", "sn", "SN", 0.9)


def test_from_lasair():
    assert record.from_lasair(LASAIR, AT) == far("lasair", "170028", "nuclear", "NT", None)


def test_records_and_far_fixture_validate(valid):
    for row in ROWS.values():
        valid(record.from_fink(row, AT))
    valid(record.from_alerce(ALERCE, AT))
    valid(record.from_lasair(LASAIR, AT))
    valid(json.loads((ROOT / "tests" / "fixtures" / "sky-schema" / "far.json").read_text()))


def test_via_outside_field_or_tns_is_refused(valid):
    with pytest.raises(ValidationError, match="'nearby' is not one of"):
        valid({**record.from_alerce(ALERCE, AT), "via": "nearby"})


def test_latest_mag_is_ab_from_flux():
    assert record.latest("fink", 1757.7882, "i", 61357.3)["mag"] == pytest.approx(23.2876, abs=1e-4)
    assert record.latest("fink", 3631e9, "g", 61357.3)["mag"] == pytest.approx(0.0, abs=1e-3)


@pytest.mark.parametrize("flux", [0, 0.0, -1810.9791, None])
def test_latest_without_positive_flux_has_no_mag(flux):
    assert record.latest("alerce", flux, "i", 61357.3) == {
        "mag": None, "band": "i", "mjd": 61357.3, "flux_njy": flux, "broker": "alerce",
    }


@pytest.mark.parametrize(
    ("id", "flux", "mag"),
    [(171194031222030448, -1810.9791, None), (170424318868062365, 1757.7882, 23.2876), (170028520219607167, -8173.8154, None)],
)
def test_from_fink_cosmos_latest(valid, id, flux, mag):
    row = {**ROWS[1], "r:diaObjectId": id, "r:midpointMjdTai": 61357.33454214936, "r:psfFlux": flux, "r:band": "i"}
    got = record.from_fink(row, AT)
    assert got["latest"] == {
        "mag": pytest.approx(mag, abs=1e-4) if mag else None, "band": "i", "mjd": 61357.33454214936, "flux_njy": flux,
        "broker": "fink",
    }
    valid(got)


LATEST = {"mag": 23.2876, "band": "i", "mjd": 61357.33454214936, "flux_njy": 1757.7882, "broker": "fink"}


@pytest.mark.parametrize(
    "bad",
    [
        {k: v for k, v in LATEST.items() if k != "broker"},
        {**LATEST, "band": "w"},
        {**LATEST, "broker": "lasair"},
        {**LATEST, "snr": 5.0},
    ],
)
def test_bad_latest_is_refused(valid, bad):
    with pytest.raises(ValidationError):
        valid({**record.from_alerce(ALERCE, AT), "latest": bad})


def test_null_latest_is_accepted(valid):
    valid({**record.from_alerce(ALERCE, AT), "latest": None})
