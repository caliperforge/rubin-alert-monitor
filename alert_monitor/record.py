import json
from math import isnan, log10

from astropy.time import Time

from alert_monitor.labels import TABLE, normalise

BANDS = {6: "u", 1: "g", 2: "r", 3: "i", 4: "z", 5: "y"}
FINK_KEYS = {
    "r:templateInstrument": "template_instrument",
    "r:mixedInstruments": "mixed_instruments",
    "r:templateVersion": "template_version",
    "r:reliability": "reliability",
}
ANTARES_KEYS = {
    "lsst_diaSource_templateInstrument": "template_instrument",
    "lsst_diaSource_mixedInstruments": "mixed_instruments",
    "lsst_diaSource_templateVersion": "template_version",
    "lsst_diaSource_reliability": "reliability",
}


def iso(mjd: float) -> str:
    return Time(mjd, format="mjd", scale="tai").utc.isot + "Z"  # pyright: ignore[reportAttributeAccessIssue]


def latest(broker: str, flux: float | None, band: str | None, mjd: float) -> dict:
    mag = -2.5 * log10(flux) + 31.4 if flux is not None and flux > 0 else None
    return {"mag": mag, "band": band, "mjd": mjd, "flux_njy": flux, "broker": broker}


def _far(
    source: str, id, ra: float, dec: float, first: float, last: float, n_obs: int, label: dict, via: str | None = None,
    latest: dict | None = None,
) -> dict:
    return {
        "schema_version": 0,
        "id": str(id),
        "lane": "far",
        "source": source,
        "ra": ra,
        "dec": dec,
        "t_first": iso(first),
        "t_last": iso(last),
        "n_obs": n_obs,
        "days_watched": last - first,
        "labels": [{"broker": source, **label}],
        **({"via": via} if via else {}),
        **({"latest": latest} if latest else {}),
    }


def _carried(src: dict, keys: dict[str, str]) -> dict:
    return {
        ours: None if (v := src[theirs]) in ("nan", "NaN") or (isinstance(v, float) and isnan(v)) else v
        for theirs, ours in keys.items()
        if theirs in src
    }


def from_fink(row: dict, at: str, via: str | None = None) -> dict:
    raw = str(row["f:main_label_classifier"])
    label = TABLE["fink"]["is_sso"] if row["f:is_sso"] else normalise("fink", raw)
    last = row["r:midpointMjdTai"]
    first = last if row["f:firstDiaSourceMjdTaiFink"] is None else row["f:firstDiaSourceMjdTaiFink"]
    return {
        **_far(
            "fink", row["r:diaObjectId"], row["r:ra"], row["r:dec"], first, last, row["r:nDiaSources"],
            {"label": label, "raw": raw, "score": row["f:clf_cats_score"], "at": at}, via,
            latest("fink", row["r:psfFlux"], row["r:band"], last) if "r:psfFlux" in row else None,
        ),
        **_carried(row, FINK_KEYS),
    }


def from_alerce(row: dict, at: str, via: str | None = None) -> dict:
    d = row.get("newest")
    return _far(
        "alerce", row["oid"], row["meanra"], row["meandec"], row["firstmjd"], row["lastmjd"], row["n_det"],
        {"label": normalise("alerce", row["class_name"]), "raw": row["class_name"], "score": row["probability"], "at": at},
        via, latest("alerce", d["psfFlux"], BANDS[d["band"]], d["mjd"]) if d else None,
    )


def from_lasair(row: dict, at: str, via: str | None = None) -> dict:
    return _far(
        "lasair", row["diaObjectId"], row["ra"], row["decl"], row["firstDiaSourceMjdTai"], row["lastDiaSourceMjdTai"],
        row["nDiaSources"],
        {"label": normalise("lasair", row["classification"]), "raw": row["classification"], "score": None, "at": at},
        via,
    )


def from_antares(locus: dict, at: str, via: str | None = None) -> dict:
    p = locus["properties"]
    label = next((c for tag in locus["tags"] if (c := normalise("antares", tag)) != "unknown"), "unknown")
    raw = json.dumps({"tags": locus["tags"], "anomaly_type": p.get("anomaly_type")})
    newest = max(locus.get("alerts", []), key=lambda a: a["mjd"], default={"properties": {}})["properties"]
    return {
        **_far(
            "antares", p["survey"]["lsst"]["dia_object_id"][0], locus["ra"], locus["dec"], p["oldest_alert_observation_time"],
            p["newest_alert_observation_time"], p["num_alerts"], {"label": label, "raw": raw, "score": None, "at": at}, via,
            {"mag": p["newest_alert_magnitude"], "band": None, "mjd": p["newest_alert_observation_time"], "flux_njy": None, "broker": "antares"},
        ),
        **_carried(newest, ANTARES_KEYS),
    }


def from_pittgoogle(ours: dict, picks: list[tuple[str, float]], at: str) -> dict:
    return {
        **ours,
        "source": "pittgoogle",
        "labels": [
            {"broker": "pittgoogle", "label": normalise("pittgoogle", raw), "raw": raw, "score": score, "at": at} for raw, score in picks
        ],
    }
