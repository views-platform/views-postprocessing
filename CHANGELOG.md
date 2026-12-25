# Changelog

What changed **for a consumer** — the launcher that pins this package, and the partner
that receives its artifacts. Not a commit log: entries here name behaviour someone
outside this repository can observe, in particular **behaviour that can turn a
previously-passing run into a failing one**.

This file exists because the version number was the only signal a consumer got
(register C-111). Releases before 1.2.0 are summarised from their tags rather than
reconstructed in detail.

## Unreleased

## 1.6.1 — 2026-12-26

**The FAO delivery uploads its history before its forecast (#396).** The order is now: the
country table, the province table, the per-cell history, then the forecast shards, the sidecar
and the run manifest last. In 1.6.0 the forecast went first, so a history upload refused after
the forecast manifest was stored left the consumer serving a new forecast with an old history.
Now the previous forecast manifest stays the newest until this run's is stored. Whether the
consumer then keeps serving the previous delivery is the consumer's behaviour: views-faoapi
reports its running service does (marked degraded), but a restart in that state does not yet.

Every check still runs before the first upload. The forecast is staged and gated (draws,
run-level facts, sidecar parity) before the history goes up, so a refused forecast uploads
nothing. A partner watching the bucket sees the history's three files arrive first.

A refused upload anywhere in the delivery now raises one torn-run error (`TornRunError`) that
names every object already in the store, the history's included, and logs them at ERROR. A
history upload refused part-way used to raise the store's own error and name nothing.

## 1.6.0 — 2026-12-23

**The FAO delivery uploads two more files, before the per-cell history.** Beside
`historical_dataset_<ts>.parquet` it now uploads `historical_country_<ts>.parquet` (store
category `historical_country`) and `historical_admin1_<ts>.parquet` (category
`historical_admin1`). They hold recorded deaths per country and per province, counted by
views-datafactory from each event's own coordinates and copied unchanged from the reference
set beside the store (`ged_*_best` renamed `lr_ged_*`, cut to the per-cell file's months).
Nothing is added up from cells. The two tables are uploaded first and the per-cell file last,
so a stored per-cell file never names a table that is not there (#384).

**All three files carry a Parquet key, `views_history`.** It is JSON naming the kind, the
lookup stamp, the contract version, the build commit, the source digest and the last complete
month. The per-cell file's entry also names both tables by filename and sha256.

**A run that passed on 1.5.2 can now stop before anything is uploaded.** The delivery refuses
when:

- the per-cell history does not end at the store's last complete month. For the December
  2026 run, views-models' FAO postprocessor must say `LAST_COMPLETE_MONTH = 563`; at 562 it
  stops;
- the store, its `index.json` and `admin1_month.parquet` name different builds, or the store
  changes build while it is read;
- a table misses a place or a month, has a duplicate, a missing or negative count, or a code
  with no name, or a province's deaths do not add up to its country's;
- the reference set cannot be read. It is read over HTTP with the host's `~/.netrc` entry for
  the store.

**Requires views-pipeline-core 3.7.0 or later.** 3.6.0 refuses the two new store categories.
Installing 1.6.0 into an environment with 3.6.0 upgrades it.

## 1.5.2 — 2026-12-16

**Four border cells change country in every delivery, history and forecast.** Cell
174669 (southern Gaza) moves from Israel to Palestine (Gaza Strip). Cells 175108
(El Paso / Ciudad Juárez), 176526 and 176527 (San Diego / Tijuana) move from the
United States to Mexico (Chihuahua; Baja California). Each is labelled by where
nearly all its recorded deaths happen, not by GAUL's area rule. All seven labels
come from one real cell of the new unit, so each also takes that cell's district
(for example, 176527 is labelled Tijuana). Every other cell keeps the labels of
1.5.1. The list is frozen in `views_postprocessing/data/gaul_lookup_exceptions.csv`
and disclosed in `docs/fao_exception_cells.md` (#385).

Country totals built by adding up cells by label move with them. Over 1990-01 to
2026-10: Israel −37,667 and Palestine +37,667; United States −41,631 and Mexico
+41,631. No cell's own values change.

**The lookup stamp gains a part:** `land_gaul@f74d3b2b+exceptions@b40e8468`. A
consumer that parses the stamp as `<region>@<8 characters>` must accept the suffix.

## 1.5.1 — 2026-12-01

**A CRAF'd run with a blank or missing publisher key now stops at the start instead of
failing in the middle.** Nothing delivers through this path yet, so no run changes
behaviour today — but if you pin an unreleased build and launch the CRAF'd postprocessor,
this is the difference you would see.

### What changed for a consumer

1.5.0 promised that the delivery refuses unless it can show that CRAF'd's own Appwrite
connection is not the shared one. For the **key** half of that connection, it did not. The
check compared the two keys only when both held a non-blank value; when either was blank or
unset it skipped the comparison and reported success, writing a line to the run log saying
the two connections used distinct credentials. It had compared no credentials.

A key set to a single space is the case that mattered, because a space passes the
is-it-declared check that catches an empty one. Such a run proceeded past the check,
resolved the contract run, downloaded every manifest, loaded the 888 KB boundary lookup, and
then failed as an authentication error from inside the delivery. It now stops before any of
that work, names which two key coordinates to compare, and prints no value.

A key with a trailing newline — what `$(cat ...)` produces — also used to reach the Appwrite
client unchanged, because the check stripped the value it compared and the code then re-read
the raw one. Both halves of the connection are now passed on as checked.

**Nothing else changes.** No new environment values, no new required coordinates, and the
UN-FAO path is untouched. If your launcher exports a real key, this release is invisible to
you.

Issue #368, register C-128, and `docs/ADRs/018_one_audience_one_connection.md` §4 is amended
to say that a pair which cannot be compared is a refusal — which it did not say before.

## 1.5.0 — 2026-11-27

**The CRAF'd delivery writes into CRAF'd's own Appwrite project.** If you pin this package
and launch the CRAF'd postprocessor, this release **requires two environment values the
previous one did not**, and it raises rather than falling back when they are missing.

### What changed for a consumer

**Two connections, not one.** The delivery reads the finished forecast run from the store
the whole platform shares, and writes CRAF'd's copy into the Appwrite project that belongs
to CRAF'd. Those have been two separate projects since 2026-11-11; this package addressed
only the shared one, so a CRAF'd delivery made before this release would have written where
the consuming API does not look — with the upload succeeding and nothing reporting it.

**New required values, for the CRAF'd path only:**

| name | what it is |
|---|---|
| `APPWRITE_CRAFD_PROJECT_ID` | CRAF'd's own Appwrite project. Already exported by views-models' launcher, which reads coordinates from the registry generically. |
| `APPWRITE_CRAFD_PUBLISHER_API_KEY` | a key for that project, issued separately from the platform key. **Not yet carried by any launcher** — views-models#755. |

Both names are minted by the Appwrite Seam Contract's coordinate registry, edition
**v1.9.1**. The UN-FAO path is unchanged and still uses one connection.

**It refuses instead of falling back.** If the CRAF'd project value is missing, blank, or
equal to the shared project's — or if the two keys are the same value — the run stops
before any byte moves and names the coordinates to compare. No value is printed. Falling
back to the shared project would be the exact failure the change prevents, so there is no
override and no degraded mode. The decision is `docs/ADRs/018_one_audience_one_connection.md`.

### What changed in what gets installed

**`views-pipeline-core` now requires `>=3.6.0`, which pulls `views-frames >=3.0.0`.** Two
major dependency versions move, not one. This affects the UN-FAO path as well, which does
not need either change — one floor serves both products, and this package has no mechanism
for a per-product floor.

The floor is a requirement rather than hygiene: Appwrite 1.8 renamed the API this package's
metadata writes use, and a key issued after that rename is refused by the old one. Below
3.6.0 the CRAF'd delivery cannot complete at all. It fails early and non-zero, before
anything is uploaded — nothing is left half-written.

Delivered bytes are unaffected: `pyarrow`, `numpy` and `pandas` are untouched.

### Notes

The forecast artifacts themselves are unchanged — same wire contract, same shards, same
manifest, same sidecar. Only the project they are written into is different.

## 1.4.0 — 2026-09-29

**Fixes an unservable delivery.** The first live UN-FAO run, earlier today, uploaded
109 of 110 objects, reported success, and was refused by views-faoapi at ingest. If you
are pinned below this version, a delivery can still complete successfully and be
unservable.

### What was wrong

The C-94 findability guard checked **two** things — the run manifest and the historical
artifact — by querying the newest document per *category*. Every wire object carries
`category="forecast"` and the manifest is uploaded last, so that query always returned
the manifest. The GAUL sidecar and the 108 shards were never asked about.

The sidecar's bytes were identical to the previous run's, the content-addressed store
correctly declined a second copy, the metadata document was updated against the **old**
file, and the upload returned a real file id for the wrong document. Nothing observed it.

### What changed for a consumer

The guard now asks two questions instead of one, and **refuses in four situations rather
than two**. A delivery that previously completed can now stop:

| | |
|---|---|
| *selection* | does the consumer's own query land on this run? — unchanged |
| *per-object* | does **every** uploaded artefact resolve under its own filename? — new |

Both raise the existing `DeliveryNotFindableError`; no new exception types. A failed
*check* still reports `FindabilityUnverifiedError` rather than condemning the delivery.

**If one of these fires after upgrading it is reporting a condition that was already
wrong and already invisible.** The refusal names every object that does not resolve, and
says so explicitly when nothing in the run is servable.

### Why this is worth taking promptly

Pooling upstream is deterministic, and every artefact's filename embeds the run id. So a
**re-run** writes new filenames over identical bytes, and the deduplication path that
took one object takes **all 110 at once** — the store creates the documents, the count is
right, and nothing is servable. Re-running is the documented remedy for a torn run, which
makes this the realistic case rather than the exotic one.

### Also in this release

- The store port gained a fifth method, `documents()`, and its documented duck-typing
  contract now lists it. A datastore built to the previous docstring would have raised
  `AttributeError` mid-delivery.
- `deliver_run`'s summary carries the upload ledger out, as `uploaded_objects`.

### Known, and not ours

`views-pipeline-core`'s `get_latest_file_id` documents *"the newest matching file based on
creation timestamp"* and takes the first element of an unsorted result. The *selection*
half of the guard has relied on that since August and can in principle raise a false
alarm. This release removes the equivalent assumption from the per-object half, which no
longer depends on document order at all. The upstream half is filed in pipeline-core.

## 1.3.0 — 2026-09-19

**No new failure modes.** A launcher that ran 1.2.0 sees nothing new stop. This release
moves two dependencies across a major version and picks up a statistics fix; the delivered
bytes are unchanged.

### Dependencies a launcher will resolve differently

- **views-frames `>=2.0.0,<3`** (was `<2`). views-frames 2.0.0 is that package's first
  MAJOR: its frame constructors now type-check `index` and raise `TypeError` on a non-index
  where they previously constructed silently. This repository passes real indexes and is
  unaffected. **Delivery bytes are identical** — shards emitted through `views_frames.io.arrow`
  hash the same under 1.10.2 and 2.0.0 at the pinned toolchain, and the ADR-013 §10
  byte-parity fixtures pass under 2.0.0 in CI. Not a contract change.
- **views-pipeline-core resolves to 3.3.0** on a locked install (was 3.0.1). The declared
  range `>=3.0.0,<4.0.0` did not change; 3.3.0 is what lifted its own `views-frames <2` cap
  and made the move above possible. A `pip install` from the tag already resolved the newest
  3.x, so a launcher installing from git sees no difference here.
- **pyarrow stays at 16.1.0.** The `<17` ceiling is deliberate and owned by #174.

### Fix picked up from upstream

- views-frames 1.11.0 corrected the published MAP-containment law, which was wrong on
  **tied draws** — failing roughly 6% of rows on zero-inflated integer count posteriors,
  this platform's primary data shape. Moving past 1.10.2 brings it in. This repository
  volunteered to take that fix first.

### Documentation a reader of the code will notice

- Both products' `UPLOAD_ENABLED` docstrings previously named a precondition that had
  already been met — faoapi's C-161 closure notice (delivered 2026-07-20) and the
  views-crafdapi selection guard (deployed 2026-08-12). They now name the gate that actually
  holds: the non-production Appwrite decision, views-appwrite#171. **The interlock itself is
  unchanged and still closed.** Nothing uploads.
- `CRAFDPostProcessorManager` has an intent contract (`docs/CICs/`), stated as a delta
  against the UN-FAO one. The README and `docs/architecture/role_and_seams.md` list every
  `delivery/` module again, and a test now keeps them complete.

### Upgrading

Nothing to change in a launcher. Environments that hold `views-frames <2` for another
reason — views-evaluation's `[frames]` extra caps it — will refuse to resolve; this
repository requests neither that package nor that extra.

## 1.2.0 — 2026-08-26

**A previously-passing delivery can now fail in three new ways. All three are
deliberate, and each replaces a silent failure with a loud one.**

### New failure modes that escape into the launcher

- **`views_postprocessing.delivery.findability.DeliveryNotFindableError`** — after
  upload, the delivery now asks the store the same question the consumer asks: *is
  the newest document under the consumer's name the one this run just uploaded?* If
  it is not, the run raises. **Previously a delivery whose artifacts landed somewhere
  the consumer could not see reported success.** (C-94)

- **`…findability.FindabilityUnverifiedError`** — raised when the check itself could
  not run, e.g. the store errored on the read-back. Deliberately distinct from
  `DeliveryNotFindableError`: "could not ask" is not "asked and got nothing".

- **`views_postprocessing.contract.source_metadata.ProducerClientUnavailable`** —
  reading the producer's `last_valid_month_id` now raises if `datafactory_query`
  cannot be loaded, whether it is absent or raises on import. **Previously a broken
  environment degraded open and shipped unobserved months as observed history.**
  A producer that publishes no boundary is still handled as before — that is a normal
  older store, and a different condition. (C-103)

- **`views_postprocessing.contract.wire.sink.TornRunError`** — a failure partway
  through uploading a run now raises a refusal naming the run, every object confirmed
  uploaded, and the object that failed. It does **not** delete anything; a torn run
  still leaves orphans, but it no longer leaves them undocumented. Note this is a
  `RuntimeError`, not a `SinkError` — `SinkError` means do-not-retry, and a torn run
  may be retried. (C-105)

### Changed data reaching the partner

- **Delivered artifacts carry a new provenance field, `observed_through`.** It records
  the producer boundary the observed-range clip used, or `null` when the boundary
  could not be read and the clip was therefore **skipped** — meaning unobserved months
  may be present. Carried in the file's `description` metadata, which is a JSON string;
  consumers that treat that field as opaque text are unaffected. (#297)

### Changed internals a direct caller would notice

- `unfao.store_port` / `crafd.store_port` `upload()` now **returns the uploaded file
  id** instead of discarding it. Required by the findability read-back above.
- `delivery.provenance.build_provenance()` gained a **required** keyword argument,
  `observed_through`. Required rather than optional because a caller that omits it is
  the failure being fixed.

### Documentation

- ADR-013 gains **§5.1a**, recording that nullable int64 GAUL code columns were
  considered and rejected, with the measured pandas round-trip behaviour that decided
  it. No `contract_version` change: the wire bytes are untouched. (#278)

### Upgrading

Nothing to change in a launcher. The three new exceptions surface conditions that were
already wrong and already silent — if one fires after upgrading, it is reporting a
pre-existing problem, not creating a new one.

## 1.1.1 — 2026-08-15

Fixes C-99. Consumers on 1.1.0 should move; see views-models#403.

## 1.1.0 — 2026-08-13

Adds the CRAF'd producer package alongside UN-FAO, and the observed-range clip that
drops months above the producer's declared boundary.

## 1.0.0 — 2026-08-01

First released version.
