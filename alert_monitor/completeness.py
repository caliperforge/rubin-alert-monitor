import csv
from datetime import UTC, datetime
from pathlib import Path

from alert_monitor import ingest, points, tns, truthfirst

SINCE = "2026-11-05"
LIVE = "2026-12-03"
BOX = (308.5, 331.5, 3.5, 26.5)
OUT = Path("results")
COLUMNS = ["name", "ra", "dec", "discoverydate", "type", "area", "alert", "template_instrument", "reliability", "errors"]
DECAM_FIELD = "DECam-320+15"
START = 20


def _lsstcam(config: dict) -> list[dict]:
    return [f for f in config["fields"] if f["name"] != DECAM_FIELD]


def area(ra: float, dec: float, config: dict) -> str | None:
    if BOX[0] <= ra <= BOX[1] and BOX[2] <= dec <= BOX[3]:
        return "DECam"
    if points.place(ra, dec, _lsstcam(config), config["radius"] / 3600) is not None:
        return "LSSTCam"
    return None


def _saving(look, saved: dict):
    def wrapped(ra: float, dec: float, at: str, fetch, spent: int):
        records, stop = look(ra, dec, at, fetch, spent)
        if stop is None:
            saved[ra, dec] = records
        return records, stop

    return wrapped


def _ask(kept: list[dict], at: str, sources) -> tuple[dict, dict]:
    found = {(r["ra"], r["dec"]): [] for r in kept}
    errors = {key: [] for key in found}
    for broker, (look, fetch) in sources.items():
        saved = {}
        _, summary = truthfirst._ask(_saving(look, saved), fetch, kept, at)
        for key in found:
            if key in saved:
                found[key] += saved[key]
            else:
                errors[key].append(f"{broker}: {summary['stop']}")
    return found, errors


def _result(row: dict, records: list[dict], errors: list[str]) -> dict:
    records = [r for r in records if r["t_last"] >= LIVE]
    instruments = sorted({r["template_instrument"] for r in records if r.get("template_instrument") is not None})
    reliability = [r["reliability"] for r in records if r.get("reliability") is not None]
    alert = "yes" if records else "unknown" if errors else "no"
    return {
        **row, "alert": alert, "template_instrument": "|".join(instruments),
        "reliability": max(reliability, default=""), "errors": "; ".join(errors),
    }


def _line(where: str, discovered: str, kind: str, objects: list[dict]) -> str:
    alerts, no, unknown = (sum(o["alert"] == a for o in objects) for a in ("yes", "no", "unknown"))
    share = f"{alerts / (alerts + no):.0%}" if len(objects) >= 20 and alerts + no else ""
    return f"| {where} | {discovered} | {kind} | {len(objects)} | {alerts} | {no} | {unknown} | {share} |"


def _table(results: list[dict], config: dict) -> str:
    names = ", ".join(f["name"] for f in _lsstcam(config))
    lines = [
        "# Completeness", "",
        (
            f"TNS objects discovered from {SINCE}, from any survey. An object counts as alerted only when a broker"
            f" record's last detection is on or after {LIVE}, when the DECam templates went live."
        ), "",
        f"- DECam: RA {BOX[0]} to {BOX[1]}, Dec {BOX[2]} to {BOX[3]}, edges included, about 507 deg².",
        f"- LSSTCam: within {config['radius']} arcsec of {names}.", "",
        "| area | discovered | type | objects | alerts | no alert | unknown | share |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for where in ("DECam", "LSSTCam"):
        group = [r for r in results if r["area"] == where]
        lines.append(_line(where, f"from {SINCE}", "all", group))
        lines.append(_line(where, f"before {LIVE}", "all", [r for r in group if r["discoverydate"][:10] < LIVE]))
        lines.append(_line(where, f"from {LIVE}", "all", [r for r in group if r["discoverydate"][:10] >= LIVE]))
        for kind in sorted({r["type"] or "none" for r in group}):
            lines.append(_line(where, f"from {SINCE}", kind, [r for r in group if (r["type"] or "none") == kind]))
    return "\n".join(lines) + "\n"


def run(rows: list[dict], at: str, out: Path = OUT, sources=truthfirst.SOURCES, config: dict | None = None) -> None:
    config = ingest.load_config() if config is None else config
    kept = []
    for r in rows:
        if r["discoverydate"][:10] < SINCE:
            continue
        ra, dec = float(r["ra"]), float(r["dec"])
        if where := area(ra, dec, config):
            kept.append({**r, "ra": ra, "dec": dec, "area": where})
    kept = kept[: config.get("limit")]
    found, errors = _ask(kept, at, sources)
    results = [_result(r, found[r["ra"], r["dec"]], errors[r["ra"], r["dec"]]) for r in kept]
    out.mkdir(parents=True, exist_ok=True)
    with (out / "completeness.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)
    (out / "completeness.md").write_text(_table(results, config))


def daily(rows: list[dict], at: str, out: Path = OUT, sources=truthfirst.SOURCES, config: dict | None = None) -> None:
    config = ingest.load_config() if config is None else config
    n = sum(
        r["discoverydate"][:10] >= LIVE and area(float(r["ra"]), float(r["dec"]), config) == "DECam" for r in rows
    )
    if n < START:
        print(f"completeness: {n}/{START} DECam-box objects since {LIVE}, not run")
        return
    run(rows, at, out, sources, config)


def main() -> None:
    with tns.OUT.open(newline="") as f:
        rows = list(csv.DictReader(f))
    daily(rows, datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))


if __name__ == "__main__":
    main()
