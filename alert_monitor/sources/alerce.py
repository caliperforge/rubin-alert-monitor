import math
import threading
from concurrent.futures import Future
from itertools import count, takewhile
from time import monotonic, sleep
from typing import cast

from alerce.core import Alerce
from astropy.time import Time

from alert_monitor import ingest, record

PAGES = 50
CEILING = 400
TIMEOUT = 60
WAITS = (30, 90)


def _timed(call, *args, **kwargs):
    def run(done):
        try:
            done.set_result(call(*args, **kwargs))
        except Exception as exc:  # noqa: BLE001
            done.set_exception(exc)

    for wait in (*WAITS, None):
        done = Future()
        threading.Thread(target=run, args=(done,), daemon=True).start()
        try:
            return done.result(timeout=TIMEOUT)
        except Exception as exc:
            detail = exc.args[0] if exc.args else None
            code = detail.get("Error code") if isinstance(detail, dict) else None
            if wait is None or not (isinstance(exc, TimeoutError) or code in range(500, 600)):
                raise
            sleep(wait)


def fetch_field(field: dict, config: dict) -> list[dict]:
    client, rows, backfill = Alerce(), [], config.get("backfill")
    window = {"lastmjd": config["lastmjd"]} if "lastmjd" in config else {}
    deadline = config.get("deadline", math.inf)
    pages = range(1, 2) if "limit" in config else count(1) if backfill else range(1, (CEILING if window else PAGES) + 1)
    for page in takewhile(lambda _: monotonic() < deadline, pages):
        got = _timed(
            client.query_objects,
            survey="lsst",
            format="json",
            ra=field["ra"],
            dec=field["dec"],
            radius=config["radius"],
            page_size=config["n"],
            page=page,
            order_by="lastmjd",
            order_mode="ASC" if backfill or window else "DESC",
            **window,
        )
        if not isinstance(got, list):
            raise ValueError(f"expected a JSON list, got {type(got).__name__}")  # noqa: TRY004
        rows += got
        if len(got) < config["n"]:
            break
    timely = takewhile(lambda _: monotonic() < deadline, rows)
    detections = (
        cast("list[dict]", _timed(client.query_detections, row["oid"], format="json", survey="lsst"))
        if backfill or (row["lastmjd"] > window["lastmjd"][0] if window else i < config["n"])
        else []
        for i, row in enumerate(timely)
    )
    return [{**row, "newest": max(d, key=lambda x: x["mjd"], default=None)} for row, d in zip(rows, detections, strict=False)]


def _pages(rows: list[dict], n: int, start: float | None) -> int:
    reached = start is not None and bool(rows) and len(rows) % n == 0 and rows[-1]["lastmjd"] <= start
    return len(rows) // n + (not reached)


def capped(results: dict[str, list[dict]], config: dict) -> dict[str, int]:
    since, keys = config["since"] or {}, [f"{f['ra']},{f['dec']}" for f in config["fields"]]
    caps = {k: CEILING if since.get(k) is not None else PAGES for k in keys}
    full = [k for k in keys if k in results and len(results[k]) == caps[k] * config["n"]]
    return {} if config.get("backfill") else {k: caps[k] for k in full}


def paging(results: dict[str, list[dict]], config: dict, failed: set[str]) -> dict:
    n, backfill, since = config["n"], config.get("backfill"), config["since"] or {}
    keys = [f"{f['ra']},{f['dec']}" for f in config["fields"]]
    called = [k for k in keys if k in results]
    caps = {k: CEILING if since.get(k) is not None else PAGES for k in keys}
    lastmjd, gap = {k: since.get(k) for k in keys}, {}
    for k in (k for k in called if k not in failed):
        mjds = [row["lastmjd"] for row in results[k]]
        if not backfill and len(results[k]) == CEILING * n and since.get(k) is not None and min(mjds) > since[k]:
            gap[k] = [since[k], min(mjds)]
        else:
            lastmjd[k] = max((m for m in [lastmjd[k], *mjds] if m is not None), default=None)
    return {
        "pages": {
            k: _pages(results[k], n, None) if backfill else min(_pages(results[k], n, since.get(k)), caps[k]) for k in called
        },
        "truncated": bool(capped(results, config)),
        "lastmjd": lastmjd,
        **({"gap": gap} if gap else {}),
    }


def records(config: dict, at: str, fetch=fetch_field):
    now = Time(at[:19], format="isot", scale="utc").tai.mjd  # pyright: ignore[reportAttributeAccessIssue]
    since, gap = config.get("since") or {}, config.get("gap") or {}
    keyed = [(f"{field['ra']},{field['dec']}", field) for field in config["fields"]]
    ordered = sorted(keyed, key=lambda kf: (since.get(kf[0]) is None, since.get(kf[0])))
    for left, (key, field) in zip(range(len(ordered), 0, -1), ordered, strict=True):
        if config.get("backfill") and key in gap:
            window = {"lastmjd": gap[key]}
        else:
            window = {} if since.get(key) is None else {"lastmjd": [since[key], now]}
        start = monotonic()
        share = start + (config.get("deadline", math.inf) - start) / left
        for row in fetch(field, {**config, **window, "deadline": share}):
            yield record.from_alerce(row, at)


def cone(ra: float, dec: float, radius: float, at: str, fetch=fetch_field):
    for row in fetch({"ra": ra, "dec": dec}, {**ingest.load_config(), "radius": radius}):
        yield record.from_alerce(row, at, via="tns")
