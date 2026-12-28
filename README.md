# rubin-alert-monitor

The Rubin Observatory telescope sends out an alert each time something in the sky changes brightness or moves. Fink, an alert broker, receives these alerts, labels each object with a guess at what it is, and serves the results to the public. Once a day, this repository downloads what Fink serves for eight patches of sky and checks whether its labels make sense. Each day's data is committed here under its date, with the results beside it. This builds a dated, public record of how good the alerts are, which can be taken to Fink as evidence.

To rerun it, use the commands under [Running](#running), or run the daily workflow by hand.

## Source

The download uses Fink's Rubin conesearch, which returns every object within a given radius of a point in the sky: `POST https://api.lsst.fink-portal.org/api/v1/conesearch` with a JSON body, `kind: across` and `output-format: json`.

## ALeRCE source

`alert_monitor/sources/alerce.py` uses the `alerce` client: `Alerce().query_objects(survey="lsst", format="json", ra, dec, radius, page_size, page, order_by="lastmjd", order_mode="DESC", lastmjd)`, with `radius` and `page_size` set from `radius` and `n` in `alert_monitor/fields.json`. It sends `GET https://api-lsst.alerce.online/object_api/list_objects`. For each field it asks for `page` 1, 2, … and stops after the first page with fewer than `n` rows, after the first page whose last row is at or before the field's watermark, or after page 400 for a field with a watermark and page 50 (5,000 rows per field at `n` = 100) for one without.

Each field's `lastmjd` is `[<that field's lastmjd in the newest earlier header>, <now, MJD TAI>]`, so a daily run fetches only objects last detected since the previous run, newest first. The LSST endpoint accepts `lastmjd` (alerce_client@12f613a95340499dab89af5c5bf5416e3e1deb29 `alerce/ms_search.py:39`). When no earlier header has a `lastmjd` for the field, it is left out and the field's whole cone is fetched up to the cap. A field that hits the 400-page ceiling before its watermark records `gap: [watermark, oldest lastmjd read]` and keeps its watermark. `--backfill` pages each recorded gap oldest first, and each other field's whole cone, until a short page, with no cap.

ALeRCE's classes come from `Alerce().query_classes("stamp_classifier_rubin_beta", "2.0.1", survey="lsst")`, which sends `GET https://api-lsst.alerce.online/classifier_api/classes` (alerce_client@12f613a95340499dab89af5c5bf5416e3e1deb29 `alerce/default_config.json`). `alert_monitor/labels_map.json` maps them as `SN` → `sn`, `SNoffnuclear` → `sn`, `notSNoffnuclear` → `unknown`, `asteroid` → `moving`, `nuclear` → `nuclear`, `off-nuclear` → `unknown`, `bogus` → `unknown`, `VS` → `variable` and `AGN` → `agn`. Off-nuclear transients are mostly supernovae, but a label that only gives a location is not promoted to a class.

## Lasair source

`alert_monitor/sources/lasair.py` sends `POST https://api.lasair.lsst.ac.uk/api/query/` for each field, with a urlencoded body: `selected` = `objects.diaObjectId,objects.ra,objects.decl,objects.nDiaSources,objects.firstDiaSourceMjdTai,objects.lastDiaSourceMjdTai,sherlock_classifications.classification`, `tables` = `objects,sherlock_classifications`, `limit` = `n`, and `conditions` = `decl BETWEEN dec±r AND ra BETWEEN ra±r/cos(dec) AND lastDiaSourceMjdTai > <last_run, or <now, MJD TAI> - 7 on a first run>`, where `r` is `radius` in degrees. The query joins each object to its Sherlock class, which becomes its label. The request and response shapes are the ones issue #7 documents. They have not yet been checked against the ZTF host, `https://lasair-ztf.lsst.ac.uk/api/`.

Every call needs a token. The token is read only from the `LASAIR_LSST_TOKEN` environment variable, which the daily workflow sets from the repository secret of the same name. A daily run makes `fields` = 8 calls, under the token's limit of 100 calls per hour, and any config that would make 90 or more calls is refused. The header entry gains `"skipped": "no token"` when the variable is empty or unset, or `"skipped": "host unreachable"` when the host's TLS certificate fails verification. Verification is never turned off.

## Fields

A field is one patch of sky: a centre given as right ascension (`ra`) and declination (`dec`), in degrees. The fields are set in `alert_monitor/fields.json`, and each is searched within a radius of 3600 arcseconds, keeping at most 100 objects (`n`):

| name | ra | dec |
|---|---|---|
| COSMOS | 150.1083 | 2.2336 |
| EDFS_a | 58.9 | -49.32 |
| ELAIS-S1 | 9.45 | -44.025 |
| ECDFS | 52.9792 | -28.1167 |
| EDFS_b | 63.6 | -47.6 |
| XMM-LSS | 35.575 | -4.8167 |
| M49/Virgo | 187.4446 | 8.0006 |
| DECam-320+15 | 320.0 | 15.0 |

These are the fields Rubin makes alerts in, listed at https://prompt-products.lsst.io, at the centres in https://github.com/lsst/rubin_scheduler/blob/f5a9d641e979163be45022855412b808da6a8af4/rubin_scheduler/utils/ddf_locations.py, except Virgo, which has no entry there and is placed at M49's position, and DECam-320+15, a one-degree sample of the first DECam-template area Rubin announced on 2026-12-03 (about 500 deg² centred on RA 320, Dec +15).

## Columns

Columns starting `r:` come from Rubin's alert. Columns starting `f:` are added by Fink. The columns are set in `alert_monitor/fields.json`: `r:diaObjectId`, `r:ra`, `r:dec`, `r:nDiaSources`, `r:midpointMjdTai`, `r:templateInstrument`, `r:mixedInstruments`, `r:templateVersion`, `r:reliability`, `f:firstDiaSourceMjdTaiFink`, `f:clf_cats_class`, `f:clf_cats_score`, `f:main_label_classifier`, `f:main_label_crossmatch`, `f:xm_tns_type`, `f:is_sso`. Times are given as MJD (Modified Julian Date, a running count of days used in astronomy) on the TAI clock (International Atomic Time): `r:midpointMjdTai` is when Rubin last detected the object, and `f:firstDiaSourceMjdTaiFink` is when Fink first saw it detected. `f:main_label_classifier` is Fink's summary label for the object, and `f:is_sso` says whether it is a known Solar System object, such as an asteroid. The checks do not use these two.

`r:diaObjectId` is Rubin's ID for an object, and `r:nDiaSources` is how many times Rubin has detected it. From alert schema v11.2 it counts detections in the last 12 months only, and so does `n_obs`, which is read from it. `f:clf_cats_class` is the label from Fink's classifier, and `f:clf_cats_score` is the classifier's confidence in that label. `f:main_label_crossmatch` is the object's type in SIMBAD, a catalogue of known astronomical objects. `f:xm_tns_type` is the object's type in TNS, the Transient Name Server. TNS is the official register of reported transients, which are objects that appear or change for a short time, such as supernovae.

## Snapshot

Written as compact gzipped JSON to `data/snapshots/<YYYY-MM-DD>.json.gz` and committed, and refused when over 50 MB gzipped:

```
{"header": {"date": "<YYYY-MM-DD>", "fields": [{"ra", "dec", "rows" | "error"}]}, "rows": [...]}
```

Each field entry carries `rows`, the count Fink returned, or `error`, as `"<ExceptionName>: <message>"`. The top-level `rows` holds one row per `r:diaObjectId` across all fields.

## Label checks

`alert_monitor/checks/labels.py` reads today's snapshot and writes one row per check to `results/label_sanity.jsonl` and a summary to `results/label_sanity.md`. The label is Fink's `f:clf_cats_class`. A row is classified when its code is one of these: 11 supernova-like (an exploding star), 12 fast transient (rises and fades within days), 13 long transient (stays bright for months or longer), 21 periodic (brightness repeats on a regular cycle, as in a pulsating star), 22 non-periodic (brightness varies with no regular cycle, as in an active galactic nucleus, or AGN: the bright centre of a galaxy, lit by gas falling into its central black hole).

- `sn_share`: the share of classified rows labelled supernova-like (11), overall, by number of detections, and by days watched. Days watched counts from Fink's first detection to the latest one.
- `score_median`: the median `f:clf_cats_score` for each code within each detection bucket. A detection bucket groups rows by how many times Rubin has detected them.
- `sn_long_lived`: supernova-like rows watched 100+ and 200+ days. A supernova fades within months, so rows watched this long are suspect.
- `sn_star_match`: supernova-like rows that SIMBAD matches to a star, a white dwarf (the dense core a dead star leaves behind), a quasar (QSO, the brightest kind of AGN) or another AGN, none of which can host a supernova. Galaxies do not count.
- `unknown_codes`: rows whose code is outside Fink's mapping.
- `crossmatch_fail`: the share of rows whose SIMBAD lookup returned `"Fail"`.
- `tns_agreement`: agreement between the label and the TNS type, on rows whose TNS type maps to a code. No percentage is given below 30 mapped rows.
- `tns_direct`: whether TNS bot credentials are set. TNS is not queried.

The table at the end of `results/label_sanity.md` compares each of today's shares with the 2026-10-18 measurement. Each row gets a verdict: `near` (close to that measurement), `data moved` (today's row count is far from that day's), or `check suspect` (anything else). The labels are Fink's and are not corrected here. A gap is evidence, not a verdict.

## Points

`alert_monitor/points.py` reads the newest `data/objects/<YYYY-MM-DD>.jsonl.gz` and writes `data/points.json`, one row per object within a field's radius, as compact columnar JSON:

```
{"date": "<YYYY-MM-DD>", "labels": [...], "fields": [{"name", "ra", "dec"}], "field": [...], "dx": [...], "dy": [...], "first": [...], "days": [...], "n": [...], "fink": [...], "alerce": [...], "score": [...], "id": [...]}
```

`fields` is each field's `name`, `ra` and `dec` from `alert_monitor/fields.json`, in its order. `field` is the position in `alert_monitor/fields.json` of the first field whose radius holds the object. `dx` and `dy` are the gnomonic offsets from that field's centre in degrees, rounded to 3 places, with `dx` positive toward increasing `ra`. `first` is `t_first` as MJD TAI, rounded to 2 places, `days` is whole days watched and `n` is `n_obs`. `fink` and `alerce` index into `labels`, the sorted normalised labels those two brokers gave, or are `null` when the broker gave none. `score` is Fink's score rounded to 2 places, or `null`. `id` is the record's id, kept as a string. `tests/test_points.py` holds the file to at most 24 gzipped bytes per row.

## Daily run

`.github/workflows/daily.yml` runs the snapshot, `ingest_all` and the label checks at 11:00 UTC daily, and on manual dispatch, then commits `data/snapshots/<YYYY-MM-DD>.json.gz`, `data/objects`, `results/label_sanity.jsonl`, `results/label_sanity.md` and `data/points.json` to main. When no field returns rows, or the gzipped snapshot is over 50 MB, no snapshot is written that day, the other steps still run and commit, and the job fails.

## Page

`.github/workflows/pages.yml` publishes `site/`, with its `sky-ui` submodule, and `data/views.json` and `data/points.json` under `data/` to GitHub Pages on each push to main and after each daily run that succeeds or fails.

## Source checks

Each number panel in `web/index.html` names its measure in `data-measure`, and shows "not yet checked against source" until `data/source_checks.json` clears it. To check a measure, take a sample of its rows back to the original source (the MPC list, the TNS file or the broker's response), confirm what its label means there, and write the entry: `{"measure", "checked": "<YYYY-MM-DD>", "method", "sample", "result": "passed" | "failed" | "unchecked", "by"}`. The number shows only while the entry has passed and its `checked` date is on or after the newest commit to each code path the page's `CODE` map lists for that measure.

## Combined run

`uv run python -m alert_monitor.ingest_all` fetches Fink, ALeRCE, Lasair, ANTARES and Pitt-Google, merges their records, validates each against the sky-schema object schema, and writes `data/objects/<YYYY-MM-DD>.jsonl.gz`, one record per line, and `data/objects/<YYYY-MM-DD>.header.json`:

```
{"date": "<YYYY-MM-DD>", "brokers": {"fink" | "alerce" | "lasair" | "antares" | "pittgoogle": {"rows", "errors", "calls", "unmapped", "newest", "new_ids", "stale", "behind_days", "behind", "status", "pages"?, "truncated"?, "lastmjd"?, "gap"?, "skipped"?, "last_run"?, "empty"?}}, "truth_skipped"?}
```

`rows` is the broker's record count, `errors` lists each failure as `"<ExceptionName>: <message>"`, `calls` counts fetches including retries, and `unmapped` counts raw labels missing from `alert_monitor/labels_map.json`. `newest` is the latest `t_last` among the broker's records, or `null` when it returned none. `new_ids` counts its ids missing from the newest earlier `<YYYY-MM-DD>.jsonl.gz`. `stale` is true when `newest` is no later than the previous header's `newest` for that broker. `behind_days` is the whole days from `newest` to the run time, or `null` when `newest` is. `behind` is true when `behind_days` is over 3. `status` is `error` when the broker was skipped or has errors and no rows, otherwise `ok` when its `new_ids` is above 0, `suspect` when another broker's is, and `quiet` when none is. The ALeRCE entry adds `pages`, the pages fetched for each `"<ra>,<dec>"` field, `truncated`, true when a field stopped at the 400-page ceiling for a field with a watermark or the 50-page cap for one without, and `lastmjd`, kept per field: the newest last-detection MJD it returned for each `"<ra>,<dec>"` field, never lower than the previous header's, or the previous header's value for a field that records a `gap`. `gap`, present when a field stopped at the 400-page ceiling before its watermark, holds `[watermark, oldest lastmjd read]` for each such field. Except on `--backfill`, the ALeRCE entry adds `Truncated: <ra>,<dec> filled <pages> pages` to `errors` for each field that stopped at its cap. When ALeRCE records an error, each field's `lastmjd` keeps the previous header's value. The Lasair entry adds `last_run`, the TAI MJD of the last pull with no error and no skip, or the previous header's value otherwise, and, when `rows` is 0, `empty`: `error`. A pull where every field query returns no rows records `NoRows` in `errors`. A failing broker contributes no rows. When no broker returns rows, or a record fails the schema, the run fails and writes nothing.

After writing, the run prints `<YYYY-MM-DD>: fink <new_ids> new, alerce <new_ids> new, lasair <new_ids> new, antares <new_ids> new, pittgoogle <new_ids> new`, followed by `; stale 3 days: <brokers>` naming each broker stale today and in the two previous headers while another broker's `newest` moved, then `; behind: <broker> <behind_days> d, …` naming each broker with `behind`, then `; failing: <broker> (<why>), …` naming each broker with errors and no rows, where `<why>` is the HTTP status or the exception name. A stale day alone may mean Rubin did not visit the eight fields that night. A broker stale 3 days while another moves is the sign of a stopped feed. The run then exits 1 when any broker is `error` or `suspect` today and has the same status in the previous header; the daily workflow still commits the day and then fails.

## Truth-first pull

`uv run python -m alert_monitor.truthfirst` reads the TNS public objects file, `tns_public_objects.csv.zip`, and keeps its Rubin rows: those whose `reporting_group` or `source_group` is `Rubin`. It asks Fink, ALeRCE, ANTARES and Lasair for every object within 2 arcsec of each row's position. Every classified object is asked every day. Unclassified objects go newest first, in batches of `UNCLASSIFIED` (500) per broker, each broker resuming at the previous header's `next`. Pitt-Google is then asked for the Rubin ids the others found. The merged records, far records marked `via: "tns"`, go to `data/truthfirst/<YYYY-MM-DD>.jsonl.gz`, and the header to `data/truthfirst/<YYYY-MM-DD>.header.json`:

```
{"date": "<YYYY-MM-DD>", "classified", "unclassified", "brokers": {"fink" | "alerce" | "antares" | "lasair": {"asked", "found", "calls", "stop", "next", "cycle_days"}, "pittgoogle": {"asked", "found", "calls", "stop"}}}
```

`classified` and `unclassified` count the Rubin rows of each kind. `asked` counts the positions asked, or for Pitt-Google the Rubin ids, `found` those that returned records, and `calls` the fetches. `stop` holds the limit hit, with Lasair stopping at `100 calls an hour spent`, or the exception that ended that broker's batch, as `"<ExceptionName>: <message>"`, or `null`. `next` is the first unclassified name the next run asks, or `null` at the end of the list. `cycle_days` is the days one full pass of the unclassified list takes.

`alert_monitor/truth.py` matches the newest objects day and the newest truth-first day to TNS, and each `data/truth.json` row carries `from`: `fields` or `pull`. A pulled object whose TNS name a field object already carries counts once, as `fields`. `uv run python -m alert_monitor.bts` downloads the ZTF Bright Transient Survey list (BTS, arXiv:2009.01242, Perley et al. 2020, ApJ 904, 35) to `data/bts/bts.csv` and the Z+LIONS list to `data/bts/zlions.csv`. For each list it did not refresh, it adds `truth_skipped` to today's objects header, `{"<source>": "HTTP <code>" | "header missing <names>" | "unreachable"}`. After the TNS rows, each object matched within 2 arcsec to a classified row of either list, BTS first, adds a row `{"id", "from", "name", "sep", "truth": {"class", "source", "redshift"}, "disagree"}`, where `source` is `bts` or `zlions` and `disagree` is true when the object's TNS type is set and differs from `class`. `data/scores.json` scores Fink, ALeRCE and Lasair, once per TNS object and broker: of the object's Rubin ids that carry the broker's newest label, the one with the highest `n_obs`, and on a tie the smaller `sep`. Each days-watched bucket in `brokers`, and each broker's `totals`, gives `n`, the objects scored, `sn_recall`, the share of supernova objects the broker labels `sn`, and `unknown`, the share it labels `unknown`. It carries `truth`: `n`, the classified TNS truth rows, split into `fields` and `pull`, `objects`, the distinct TNS names among them, and `bts` and `zlions`, the survey rows from each list. Survey rows do not score brokers.

## Completeness

`uv run python -m alert_monitor.completeness` reads `data/tns/objects.csv` and keeps the objects discovered from 2026-11-05, from any survey, in one of two areas: DECam, the box RA 308.5 to 331.5 and Dec 3.5 to 26.5, edges included (about 507 deg²), or LSSTCam, within `radius` of any of the seven fields other than DECam-320+15. It asks Fink, ALeRCE, ANTARES and Lasair for every object within 2 arcsec of each, one batch per broker, so Lasair's 100-calls-an-hour stop counts across all objects.

`results/completeness.csv` holds one row per object: `name,ra,dec,discoverydate,type,area,alert,template_instrument,reliability,errors`. Only records whose `t_last` is on or after 2026-12-03, when the DECam templates went live, count. `alert` is `yes` when any broker returned such records, `no` when every broker answered with none, and `unknown` otherwise. `template_instrument` is the distinct template instruments across all brokers' records, joined with `|`, and `reliability` the highest. `errors` lists `"<broker>: <stop>"` for each broker that left the object unanswered, joined with `; `.

`results/completeness.md` states both areas, then counts objects, alerts, no alert and unknown per area: overall, for those discovered before 2026-12-03 and from 2026-12-03, and per TNS type. `share` is alerts / (alerts + no alert), left blank under 20 objects or when no object was answered.

## Running

- `uv run pytest` runs the offline tests.
- `uv run pytest -m live` calls Fink and writes today's snapshot, calls ALeRCE for the second field, and calls Lasair for the first field.
- `uv run python -m alert_monitor.ingest` writes today's snapshot.
- `uv run python -m alert_monitor.ingest_all` writes today's merged objects and header.
- `uv run python -m alert_monitor.ingest_all --backfill` does the same, filling each recorded ALeRCE gap and fetching each other whole ALeRCE cone without the page cap.
- `uv run python -m alert_monitor.truthfirst` writes today's truth-first records and header.
- `uv run python -m alert_monitor.completeness` writes `results/completeness.csv` and `results/completeness.md` from `data/tns/objects.csv`.
- `uv run python -m alert_monitor.bts` downloads the BTS and Z+LIONS lists to `data/bts`.
- `uv run python -m alert_monitor.checks.labels` runs the label checks on today's snapshot.
- `uv run python -m alert_monitor.points` writes `data/points.json` from the newest objects day.
- `uv run python -m alert_monitor.hosts --fields-cache ~/cf_work/rubin-hosts` adds host-galaxy redshifts for ids missing from `data/hosts.json`.
- `uv run python -m alert_monitor.hosts --fields-cache <dir> --cache-release <tag>` does the same, first filling an empty `<dir>` with the eight field parquet files from release `<tag>` via `gh release download`.
- `uv run python -m alert_monitor.hosts --fields-cache <dir> --build <i>` writes field `<i>`'s sweeps and parquet file into `<dir>`. The `hosts-cache` workflow, run by hand, does this for each of the eight fields and uploads them to release `hosts-cache-v2`, which the daily run restores from.
- `uv run python -m alert_monitor.hosts --check --fields-cache ~/cf_work/rubin-hosts` writes `data/hosts_check.json` (the photo-z vs spec-z check and hk counts per Fink label, per field and in total) and leaves `data/hosts.json` unchanged.
- `gh workflow run daily.yml`, or **Run workflow** on the Actions tab, runs the daily job by hand.
