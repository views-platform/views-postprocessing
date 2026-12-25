"""The Hop-B sink orchestrator (ADR-013 §4, §5, §6, §11.4 — epic #105; streaming
per-target since the run-0 OOM fix, 2026-07-27).

Composes the wire in the contract's order with the store injected as a port
(DIP) and every value passed through from declarations or Hop-A headers — the
sink mints nothing (§10.2). Memory-bounded by construction: targets are
**leases** (anything with ``.run_id`` and ``.load() -> (frame, headers)``), and
each target's frame lives only for its own gate + shard-writing, then is
released. Peak resident data ≈ one target, never the whole run.

Per target: load (verified, curated by the lease) → **§6 policy gate** → month
shards → release. Run-level facts (run_id, month set, cell set) are checked
incrementally against the first target — a ragged run refuses loud (§4.2).
Then: sidecar built + parity-checked (§5.2) → run manifest **uploaded LAST**
(§4.2, the commit marker; the sidecar is inside the commit) → every document
under the §4.1a fields with the pinned consumer name. Staging goes into a
per-run_id subdirectory; each upload is ledger-logged.

**The §11.4 interlock:** ``upload_enabled`` defaults to
``upload_enabled=False`` — the default configuration stages locally
and makes ZERO store calls; enabling requires an explicit launch declaration,
first live enablement gated on faoapi's C-161 closure.

Note (pipeline-core C-217): manifest bytes are NOT hash-stable through the
store (SDK JSON re-serialization) — never hash-verify manifest bytes; only
shard/sidecar binaries are hash-stable.

Upload store-port surface::

    upload(file_path, *, filename, name, doc_type, category, loa, targets) -> None
"""

from __future__ import annotations

import logging
from pathlib import Path

from views_postprocessing.delivery.draws import assert_draws_uncollapsed
from views_postprocessing.delivery.parity import assert_gid_set_parity
from views_postprocessing.contract.frame_extraction import cells_of, month_slice
from views_postprocessing.contract.wire.naming import run_manifest_name
from views_postprocessing.contract.wire.run_manifest import build_run_manifest
from views_postprocessing.contract.wire.shard import write_shard
from views_postprocessing.contract.wire.sidecar import build_sidecar, write_table

logger = logging.getLogger(__name__)

SHARD_DOC_TYPE = "sampled_forecast_shard"
MANIFEST_DOC_TYPE = "sampled_forecast_manifest"
SIDECAR_DOC_TYPE = "sampled_forecast_sidecar"


class SinkError(ValueError):
    """The assembled run cannot be delivered as declared."""


class TornRunError(RuntimeError):
    """An upload failed partway, leaving objects in the partner store.

    Deliberately **not** a ``SinkError``. That family means "the assembled run cannot be
    delivered as declared" — malformed input, where retrying is pointless; a tear is a
    transient infrastructure failure with the opposite retry semantics, and
    ``tests/test_hop_b_sink_e2e`` already uses ``pytest.raises(SinkError)`` as the
    malformed-run assertion. Sharing a base would let any future orchestration layer
    that treats ``SinkError`` as do-not-retry silently swallow store outages. Same
    reasoning, same base, as ``delivery.findability``'s two error types.
    """


def torn_run_error(run_id, failed_on, uploaded, total, exc) -> TornRunError:
    """The refusal for a run that died mid-upload, naming what may be left (C-105).

    The contract handles the *consumer's* side correctly and by design: the run manifest
    is uploaded last, so a torn attempt has no commit marker and is invisible rather
    than half-visible (§4.2). What it does not handle is our side — the objects that did
    land stay there, and until this existed nothing recorded that they had. At run-0
    scale a retry adds ~110 more under the same names.

    **Nothing is deleted here, deliberately.** Removing objects from a partner bucket is
    irreversible and an operator decision, not a delivery-path one; the neighbouring
    delete surface is its own open question (C-58, views-pipeline-core #333, blocked on
    a test key). This turns an invisible mess into a documented one, which is the part
    this repository can honestly own.
    """
    landed = ", ".join(f"{u['name']}#{u['file_id']}" for u in uploaded[:5])
    more = "" if len(uploaded) <= 5 else f" (+{len(uploaded) - 5} more; full ledger logged at ERROR)"
    confirmed = (
        f"Confirmed in the partner store, and NOT removed: {landed}{more}."
        if uploaded
        else "Nothing is confirmed in the partner store — this was the first upload."
    )
    # ADR-008: logged persistently AND raised — and the COMPLETE ledger goes here
    # rather than into the message, which truncates at five. The per-upload ledger
    # above is `logger.info`, and nothing in this package sets a level: pipeline-core
    # removed its own `setLevel` precisely so the application owns it. A launcher
    # running at WARNING would therefore have written no file_id anywhere, and the
    # message's pointer to "the run log" would have been a promise to an empty file —
    # leaving the operator diffing the bucket by hand, which is the state C-105 exists
    # to remove. At ERROR the ledger survives any level a launcher is likely to choose.
    logger.error(
        "run %s TORN on %s: complete upload ledger follows (%d object(s) confirmed)",
        run_id, failed_on, len(uploaded),
    )
    for entry in uploaded:
        logger.error("  TORN-LEDGER run=%s name=%s file_id=%s", run_id, entry["name"], entry["file_id"])

    return TornRunError(
        f"run {run_id!r} is TORN: {len(uploaded)} of {total} objects were confirmed "
        f"uploaded before {failed_on!r} failed ({type(exc).__name__}: {exc}).\n"
        f"{confirmed}\n"
        f"{failed_on!r} MAY ALSO HAVE LANDED, as a file carrying no metadata document — "
        "the store reports failure *after* uploading the file when the document write "
        "fails, which is the C-79 orphan shape. Check for it as well as anything listed above; "
        "it is the likeliest orphan of the whole run.\n"
        "The manifest upload did not report success, so the consumer almost certainly "
        "cannot see this run's forecast (§4.2 — the manifest is the commit marker). A "
        "per-cell history file listed above CAN be selected by the consumer (#396). Verify that "
        "before re-running: a re-run uploads every object again under the same names, "
        "and whether the store supersedes or duplicates is not something this "
        "repository asserts. See docs/operations/correction_procedure.md and C-105."
    )


def deliver_run(
    per_target: dict,
    *,
    lookup,
    staging_dir: Path,
    consumer_name: str,
    s_min: int,
    store=None,
    upload_enabled: bool = False,
) -> dict:
    """Deliver one run to the partner bucket (or stage it, when the interlock holds).

    ``per_target`` maps target → lease (``.run_id``, ``.load()``); production
    leases come from ``source_selection.resolve_run``, tests pass trivial ones.
    Returns a summary dict (run_id, records, ``uploaded`` flag, staging path).

    ``stage_run`` then ``upload_run``. A caller that must upload something else
    between the two — after every check has passed, before the first forecast byte —
    calls them itself (the FAO manager does, for its history: #396).
    """
    summary = stage_run(per_target, lookup=lookup, staging_dir=staging_dir, s_min=s_min)
    if not upload_enabled:
        logger.info(
            "ADR-013 upload interlock holding (upload_enabled=False): run %s staged "
            "at %s, ZERO store calls. First live enablement is gated on C-161.",
            summary["run_id"],
            summary["staging_dir"],
        )
        return summary
    return upload_run(summary, store=store, consumer_name=consumer_name)


def stage_run(per_target: dict, *, lookup, staging_dir: Path, s_min: int) -> dict:
    """Load, gate and stage one run: shards, sidecar, run manifest. ZERO store calls.

    Every refusal the forecast leg has (§6 draws, run-level facts, sidecar parity)
    fires here, so a caller can finish all checks before its first upload.
    """
    if not per_target:
        raise SinkError("empty run: no targets to deliver.")

    reference: tuple | None = None  # (run_id, months_tuple, gids) from target #1
    staging: Path | None = None
    shard_records: list = []

    for target, lease in per_target.items():
        frame, headers = lease.load()

        # 1. §6 policy gate — before any of this target's bytes are staged.
        assert_draws_uncollapsed(
            frame.values, headers[0]["sample_count"], s_min=s_min, label=f"forecast[{target}]"
        )

        # 2. Run-level facts, checked incrementally (§4.2: ONE run_id, ONE month
        #    set, ONE cell set across the whole run — ragged runs are malformed).
        run_ids = {h["run_id"] for h in headers}
        if len(run_ids) != 1:
            raise SinkError(f"target {target!r} headers disagree on run_id: {sorted(run_ids)}.")
        facts = (
            next(iter(run_ids)),
            tuple(sorted(int(h["time_id"]) for h in headers)),
            frozenset(cells_of(frame)),
        )
        if reference is None:
            reference = facts
            staging = Path(staging_dir) / facts[0]  # per-run_id subdir
            staging.mkdir(parents=True, exist_ok=True)
        else:
            for name, ours, theirs in zip(("run_id", "months", "cell set"), reference, facts):
                if ours != theirs:
                    detail = f"{len(ours)} vs {len(theirs)} cells" if name == "cell set" else f"{ours!r} vs {theirs!r}"
                    raise SinkError(
                        f"targets disagree on {name} ({detail}) — a ragged run is malformed (§4.2)."
                    )

        # 3. This target's shards (§4.1) — producer headers re-embedded untouched.
        for header in headers:
            values, time, unit = month_slice(frame, header["time_id"])
            name, sha = write_shard(values, time, unit, header=header, directory=staging)
            shard_records.append(
                {"name": name, "target": target, "time_id": header["time_id"], "sha256": sha}
            )
        del frame  # release before the next target loads (the OOM fix)

    run_id, months, gids = reference

    # 4. Sidecar (§5) — built, parity-checked, staged.
    table = build_sidecar(lookup, gids)
    assert_gid_set_parity(gids, table.column("priogrid_id").to_pylist())
    sidecar_file, sidecar_sha = write_table(table, run_id=run_id, directory=staging)
    sidecar_record = {"name": sidecar_file, "sha256": sidecar_sha}

    # 5. Run manifest (§4.2) — staged; uploaded LAST below.
    manifest_bytes = build_run_manifest(
        run_id=run_id,
        targets=list(per_target),
        shard_records=shard_records,
        expected_months=list(months),
        expected_cell_count=len(gids),
        sidecar_record=sidecar_record,
    )
    manifest_file = run_manifest_name(run_id)
    (staging / manifest_file).write_bytes(manifest_bytes)

    summary = {
        "run_id": run_id,
        "targets": list(per_target),
        "shards": shard_records,
        "sidecar": sidecar_record,
        "manifest": manifest_file,
        "staging_dir": str(staging),
        "uploaded": False,
    }

    return summary


def upload_run(summary: dict, *, store, consumer_name: str, already_uploaded: list = ()) -> dict:
    """Upload a run ``stage_run`` staged: shards → sidecar → run manifest LAST.

    Returns the summary with ``manifest_file_id``, ``uploaded_objects`` and
    ``uploaded=True``. A failure part-way raises ``TornRunError`` naming what landed.

    ``already_uploaded``: objects an earlier leg of the same delivery put in the store (the FAO
    history, #396). They are not this run's objects, but a tear must name them too: the store
    is not clean just because this was the first forecast upload.
    """
    if store is None:
        raise SinkError("upload enabled but no store provided — refusing to guess.")
    run_id, staging = summary["run_id"], Path(summary["staging_dir"])
    shard_records, sidecar_file = summary["shards"], summary["sidecar"]["name"]
    manifest_file, run_targets = summary["manifest"], summary["targets"]
    summary = dict(summary)

    common = {"name": consumer_name, "category": "forecast", "loa": "pgm"}

    # The ledger is kept in memory as well as in the log, so a torn run can say what
    # it left behind rather than leaving an operator to diff the bucket (C-105).
    uploaded: list[dict] = []
    prior = list(already_uploaded)
    total = len(prior) + len(shard_records) + 2  # earlier legs + shards + sidecar + manifest

    def _upload(file_name: str, doc_type: str, targets: list):
        try:
            file_id = store.upload(
                staging / file_name, filename=file_name, doc_type=doc_type, targets=targets, **common
            )
        except Exception as exc:
            raise torn_run_error(run_id, file_name, [*prior, *uploaded], total, exc) from exc
        uploaded.append({"name": file_name, "file_id": file_id, "doc_type": doc_type})
        logger.info(  # the ledger — file_id included, it is the only persistent record
            "uploaded %s (type=%s, run=%s, file_id=%s)", file_name, doc_type, run_id, file_id
        )
        return file_id

    for record in shard_records:
        _upload(record["name"], SHARD_DOC_TYPE, [record["target"]])
    _upload(sidecar_file, SIDECAR_DOC_TYPE, list(run_targets))
    # The manifest is uploaded LAST, so it is the newest `category="forecast"` document
    # in the store — which is exactly what the consumer's query returns. Carried out so
    # the C-94 read-back can assert the consumer would find THIS run (register C-94).
    summary["manifest_file_id"] = _upload(manifest_file, MANIFEST_DOC_TYPE, list(run_targets))
    # The ledger leaves with the summary so the manager can verify EVERY object by
    # filename, not just the commit marker (C-94, #312). It already exists for the
    # torn-run refusal; carrying it out costs nothing and is the only record of what
    # this run actually put in the bucket.
    summary["uploaded_objects"] = [
        {**u, "category": common["category"]} for u in uploaded
    ]
    summary["uploaded"] = True
    return summary
