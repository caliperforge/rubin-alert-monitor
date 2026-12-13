import os
import sys
from datetime import UTC, date, datetime, timedelta
from math import cos, radians

from alert_monitor import ingest
from alert_monitor.sources import lasair


def box(field: dict, r: float) -> str:
    ra, dec, dra = field["ra"], field["dec"], r / cos(radians(field["dec"]))
    return f"(decl BETWEEN {dec - r} AND {dec + r} AND ra BETWEEN {ra - dra} AND {ra + dra})"


def main(today: str, fetch=lasair.fetch) -> None:
    config = ingest.load_config()
    token = os.environ.get("LASAIR_LSST_TOKEN")
    if not token:
        sys.exit("no LASAIR_LSST_TOKEN")
    boxes = " OR ".join(box(field, config["radius"] / 3600) for field in config["fields"])
    end = date.fromisoformat(today)
    for back in range(7, 0, -1):
        day = end - timedelta(days=back)
        lo, hi = (lasair.mjd(f"{d}T00:00:00Z") for d in (day, day + timedelta(days=1)))
        conditions = f"({boxes}) AND lastDiaSourceMjdTai > {lo} AND lastDiaSourceMjdTai <= {hi}"
        query = {"selected": lasair.SELECTED, "tables": "objects,sherlock_classifications", "conditions": conditions, "limit": config["n"]}
        rows = fetch("query/", query, token)
        if not isinstance(rows, list):
            raise TypeError(f"expected a JSON list, got {rows!r}")
        print(day, len(rows), max((row["lastDiaSourceMjdTai"] for row in rows), default="-"))


if __name__ == "__main__":
    main(datetime.now(UTC).strftime("%Y-%m-%d"))
