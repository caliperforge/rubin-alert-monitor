from itertools import islice

from antares_client.search import search
from astropy.coordinates import SkyCoord

from alert_monitor import ingest, record
from alert_monitor.sources import lasair


def fetch(query: dict, limit: int) -> list[dict]:
    # search's limit is the page size; it pages on through every match.
    return [
        {
            "locus_id": locus.locus_id, "ra": locus.ra, "dec": locus.dec, "tags": locus.tags, "properties": locus.properties,
            "alerts": [{"mjd": a.mjd, "properties": a.properties} for a in locus.alerts],
        }
        for locus in islice(search(query, limit), limit)
    ]


def query(ra: float, dec: float, r: float, since: float) -> dict:
    location = SkyCoord(ra, dec, unit="deg").to_string("hmsdms")
    return {"query": {"bool": {"filter": [
        {"sky_distance": {"radius": f"{r} degree", "location": location}},
        {"range": {"properties.newest_alert_observation_time": {"gte": since}}},
        {"exists": {"field": "properties.survey.lsst.dia_object_id"}},
    ]}}}


def records(config: dict, at: str, fetch=fetch):
    r = config["radius"] / 3600
    since = lasair.mjd(at) - 7 if config.get("last_run") is None else config["last_run"]
    for field in config["fields"]:
        for locus in fetch(query(field["ra"], field["dec"], r, since), config["n"]):
            yield record.from_antares(locus, at)


def cone(ra: float, dec: float, radius: float, at: str, fetch=fetch):
    for locus in fetch(query(ra, dec, radius / 3600, 0), ingest.load_config()["n"]):
        yield record.from_antares(locus, at, via="tns")
