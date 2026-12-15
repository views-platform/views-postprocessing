"""Fidelity guards for the committed ADR-011 GAUL lookup (register C-43 / C-59 / C-61).

``views_postprocessing/data/gaul_lookup.parquet`` is a 64,742-row binary that the
enricher, the historical builder and the wire sidecar all treat as ground truth.
Until 2026-07-31 nothing verified it: every downstream gate checks **presence**
(nulls, cell counts, gid-set equality) and none checked **values**. The migration
plan's own old-vs-new diff (#20 Stage 2 / #23) was signed off without being
produced, and the comparator was deleted in PR #42 — so the backward check is
unrecoverable and C-43 stood open with global data already delivered to FAO.

The check that *is* available runs **forwards**: the lookup is a transcription of
views-datafactory's area-majority GAUL parquets plus a closed-form gid->lat/lon
formula, so both halves can be re-derived from the producer. That was run by hand
on 2026-07-31 (zero mismatches on all four links, including the delivered run-0
sidecar bytes); this module makes it a standing guarantee instead of a session
result. C-43 closes on these tests being green, not on that transcript.

**Scope, deliberately.** These tests prove the lookup faithfully *transcribes* the
producer's assignment. They cannot prove the assignment is *correct* — if
views-datafactory puts a cell in the wrong country, every test here still passes.
That is views-datafactory#387 (square-degree area math at high latitudes), and it
must not be conflated with what this file guarantees.

**Split by the artifact each test actually reads** — four gates, not two, and the
distinction is load-bearing (corrected 2026-08-17):

  * **always-on** — self-consistency of the committed artifact, its wire-cast dtype
    stability, and the coordinate formula against a committed PRIO-GRID sample.
    Touches no sibling; runs anywhere, including CI.
  * **`_needs_region_pgids`** — needs only `src/datafactory_query/*_pgids.json`, which
    views-datafactory **tracks**. A plain checkout suffices, so this runs in CI too.
  * **`_needs_gaul_parquets`** — needs `data/raw/gaul_admin/*.parquet`, **untracked**
    upstream. A checkout is not enough (C-46).
  * **`_needs_priogrid_dbf`** — needs the PRIO-GRID shapefile, likewise untracked.

Until 2026-08-17 all four sibling-aware tests shared one gate keyed to the parquets,
so two tests that read no parquets — and one that reads no sibling at all — sat dark
in CI for no reason. Gating a test on an artifact it does not read is the same mistake
that made a tracked directory stand in for untracked files; both are recorded in C-46.

**The rule this file now follows: a gate names the artifact its test opens.** Anything
looser has failed here three times — a directory standing in for files, one mark
serving four dependencies, and a path built from a `None` checkout before the
`.exists()` that was supposed to guard it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from tests.conftest import sibling_repo
from views_postprocessing.delivery import coverage
from views_postprocessing.contract.gaul_schema import (
    CODE_COLS,
    COORD_COLS,
    METADATA_COLS,
    NAME_COLS,
    SOURCE_RENAME,
    xcoord,
    ycoord,
)

_REPO = Path(__file__).resolve().parent.parent
_LOOKUP = _REPO / "views_postprocessing" / "data" / "gaul_lookup.parquet"
_GROUND_TRUTH = _REPO / "tests" / "fixtures" / "priogrid_geometry" / "priogrid_centres_sample.json"

# The lookup is built for this region; its count is pinned in delivery/coverage.py.
_REGION = "land_gaul"

_DATAFACTORY = sibling_repo("views-datafactory")
_GAUL_ADMIN = None if _DATAFACTORY is None else _DATAFACTORY / "data" / "raw" / "gaul_admin"

#: Gate on the FILES this half reads, never on the directory that holds them.
#:
#: `data/raw/gaul_admin/` **is** tracked in views-datafactory — it carries
#: `supplement_azores.geojson` — while the seven GAUL parquets beside it are not. So
#: `.is_dir()` is true in any fresh checkout, the comparison below then runs, and it
#: dies on `FileNotFoundError: .../gaul0_code.parquet` instead of skipping.
#:
#: That is exactly what happened on 2026-08-03, and it is the whole reason
#: views-datafactory was withdrawn from CI (C-46, and the note in
#: `tests/conftest.py::SIBLINGS` that this commit corrects). The cause was read as
#: "the sibling cannot be checked out" when it was "this gate asks the wrong
#: question". The neighbouring PRIO-GRID check at the bottom of this file already
#: had it right, gating on `priogrid_cell.dbf` itself.
#:
#: Named for what it gates rather than for the repository the files live in. The old
#: name, `_HAS_DATAFACTORY`, asserted the same conflation the bug did: a checkout can
#: be present while these are absent, and that is the normal case in CI.
_HAS_GAUL_PARQUETS = _GAUL_ADMIN is not None and all(
    (_GAUL_ADMIN / f"{src}.parquet").exists() for src in SOURCE_RENAME
)
_needs_gaul_parquets = pytest.mark.skipif(
    not _HAS_GAUL_PARQUETS,
    reason=(
        "the producer's GAUL parquets (data/raw/gaul_admin/*.parquet) are not present. "
        "They are NOT in views-datafactory's git repository, so a checkout alone is not "
        "enough and CI cannot run this comparison — see C-46. On a developer machine, "
        "point VIEWS_DATAFACTORY at a checkout that has them."
    ),
)

#: The region's pgid list, which views-datafactory DOES track — so a plain checkout is
#: enough and this runs in CI. Kept separate from the parquet gate on purpose: gating a
#: test on an artifact it does not read is how the whole 2026-08-03 confusion started.
_REGION_PGIDS = (
    None if _DATAFACTORY is None
    else _DATAFACTORY / "src" / "datafactory_query" / f"{_REGION}_pgids.json"
)
#: The PRIO-GRID shapefile, also untracked upstream. Declared here rather than built
#: inside the test: `_DATAFACTORY` is None when nothing resolves, and `None / "data"`
#: is a TypeError, not a skip. The test used to be shielded from that by a mark it did
#: not need; removing the mark exposed it, which is the third instance in this file of
#: a gate and its test disagreeing about what must exist.
_PRIOGRID_DBF = (
    None if _DATAFACTORY is None
    else _DATAFACTORY / "data" / "raw" / "priogrid" / "shapefile" / "priogrid_cell.dbf"
)
_needs_priogrid_dbf = pytest.mark.skipif(
    _PRIOGRID_DBF is None or not _PRIOGRID_DBF.exists(),
    reason=(
        "the PRIO-GRID shapefile (data/raw/priogrid/shapefile/priogrid_cell.dbf) is not "
        "present. Like the GAUL parquets it is not tracked in views-datafactory, so a "
        "checkout alone is not enough and CI cannot run this half."
    ),
)

_needs_region_pgids = pytest.mark.skipif(
    _REGION_PGIDS is None or not _REGION_PGIDS.exists(),
    reason=(
        f"views-datafactory checkout not found, or it does not carry "
        f"src/datafactory_query/{_REGION}_pgids.json — set VIEWS_DATAFACTORY=/path/to/"
        "views-datafactory, or place it alongside this repo. Unlike the GAUL parquets "
        "this file IS tracked upstream, so a checkout alone is enough."
    ),
)


@pytest.fixture(scope="module")
def lookup():
    assert _LOOKUP.exists(), f"the ADR-011 lookup is missing: {_LOOKUP}"
    return pq.read_table(_LOOKUP)


@pytest.fixture(scope="module")
def lookup_meta():
    raw = pq.read_metadata(_LOOKUP).metadata or {}
    return {k.decode(): v.decode() for k, v in raw.items() if k != b"pandas"}


@pytest.fixture(scope="module")
def gids(lookup):
    return lookup.column("priogrid_gid").to_numpy()


# ── always-on: the committed artifact must be self-consistent ────────────────


def test_lookup_key_is_unique(gids):
    """C-59: a duplicated gid silently inflates the legacy pandas delivery.

    ``enrichment.py`` left-merges on this key, so a duplicate multiplies rows for
    the affected cell — with every metadata value present and non-null, so the
    null gate passes, and with the distinct-cell count unchanged, so the coverage
    gate passes too. Nothing downstream can see it; it has to be caught here.
    """
    unique = np.unique(gids)
    assert unique.size == gids.size, (
        f"the GAUL lookup has {gids.size - unique.size} duplicate gid(s) — the legacy "
        "merge would inflate rows invisibly to every downstream gate (C-59)."
    )


def test_lookup_has_no_nulls(lookup):
    for col in METADATA_COLS:
        assert lookup.column(col).null_count == 0, (
            f"lookup column {col!r} has nulls; the lookup must contain only complete "
            "cells so that an absent cell (not a partial one) is what fails downstream."
        )


def test_lookup_carries_no_sentinel_codes(lookup):
    """C-61: ``-1`` is non-null, so no downstream gate would ever catch it.

    Shipping ``-1`` as a country/admin code is the resolved C-35 defect returning
    through a different door. The builder guards this with a bare ``assert``,
    which ``python -O`` strips — so the artifact is re-checked here.
    """
    for col in CODE_COLS:
        values = lookup.column(col).to_numpy(zero_copy_only=False).astype("float64")
        assert not np.any(values == -1), (
            f"lookup column {col!r} contains the -1 sentinel — this is C-35 (invalid "
            "codes delivered to FAO) recurring, and it is non-null so nothing downstream "
            "would reject it (C-61)."
        )


def test_lookup_names_are_non_empty(lookup):
    for col in NAME_COLS:
        values = lookup.column(col).to_pylist()
        empty = sum(1 for v in values if v is None or str(v).strip() == "")
        assert empty == 0, f"lookup column {col!r} has {empty} empty name(s)."


def test_lookup_columns_are_exactly_the_contract(lookup):
    present = [c for c in lookup.column_names if not c.startswith("__")]
    assert set(present) == {"priogrid_gid", *METADATA_COLS}, (
        f"lookup schema drifted from the 9-column contract: {sorted(present)}"
    )


def test_lookup_cell_count_matches_the_pinned_region_count(gids):
    """The artifact and the delivery's coverage contract must agree.

    If these diverge, either the lookup was rebuilt for a different region or the
    pin in ``delivery/coverage.py`` is stale — both ship wrong coverage.
    """
    expected = coverage.expected_for(_REGION)
    assert expected is not None, f"{_REGION} is unpinned in delivery/coverage.py"
    assert gids.size == expected, (
        f"lookup has {gids.size} cells but delivery/coverage.py pins {expected} for "
        f"{_REGION!r}. One of the two is stale."
    )


def test_lookup_excludes_the_gaul_uncovered_cells(gids):
    """The excluded cells have no GAUL assignment; they must not be in the lookup."""
    leaked = set(gids.tolist()) & set(coverage.excluded_for(_REGION))
    assert not leaked, (
        f"{len(leaked)} GAUL-uncovered cell(s) are present in the lookup: "
        f"{sorted(leaked)[:10]}. These would attribute partner rows to a non-country."
    )


def test_coordinate_formula_matches_priogrid_ground_truth():
    """The gid->lat/lon formula against authoritative PRIO-GRID cell centres.

    This is the highest-leverage check in the module. ``gaul_schema.xcoord/ycoord``
    derive coordinates arithmetically rather than reading them from the producer,
    so a transposed row/col, an off-by-one, or a hemisphere flip would put a plausible
    wrong coordinate on **every** cell — non-null, correctly typed, and invisible to
    every gate in the delivery chain.

    The fixture samples grid corners, row boundaries, the equator crossing and an
    even spread, so the failure modes above cannot all pass by coincidence.
    """
    truth = json.loads(_GROUND_TRUTH.read_text())["cells"]
    bad = []
    for gid_s, want in truth.items():
        gid = int(gid_s)
        if abs(xcoord(gid) - want["xcoord"]) > 1e-9:
            bad.append((gid, "xcoord", want["xcoord"], xcoord(gid)))
        if abs(ycoord(gid) - want["ycoord"]) > 1e-9:
            bad.append((gid, "ycoord", want["ycoord"], ycoord(gid)))
    assert not bad, f"coordinate formula diverged from PRIO-GRID ground truth: {bad[:5]}"


def test_lookup_coordinates_were_built_with_that_formula(lookup, gids):
    """Every stored coordinate must equal the formula applied to its own gid."""
    want_x = np.array([xcoord(int(g)) for g in gids])
    want_y = np.array([ycoord(int(g)) for g in gids])
    got_x = lookup.column("pg_xcoord").to_numpy(zero_copy_only=False)
    got_y = lookup.column("pg_ycoord").to_numpy(zero_copy_only=False)
    assert np.abs(got_x - want_x).max() == 0.0, "stored pg_xcoord disagrees with the formula"
    assert np.abs(got_y - want_y).max() == 0.0, "stored pg_ycoord disagrees with the formula"


def test_lookup_declares_its_provenance(lookup_meta):
    """C-60: the traceability stamp must be present rather than degrading silently.

    ``enrichment._read_version`` falls back to ``"unknown"`` when this metadata is
    absent or reshaped, so the field that ties a delivery to its lookup build can
    vanish without any gate noticing. At minimum the build must declare itself.
    """
    for key in ("adr", "region", "n_cells"):
        assert key in lookup_meta, f"lookup parquet metadata is missing {key!r}"
    assert lookup_meta["region"] == _REGION
    assert int(lookup_meta["n_cells"]) == coverage.expected_for(_REGION)


def test_lookup_version_stamp_resolves(lookup):
    """The stamp the delivery provenance carries (C-15) must not be 'unknown'.

    Read through ``gaul_lookup.version`` — the declared reader the delivery itself uses.
    It was read through ``GaulLookupEnricher`` until that object was retired (#90, C-75);
    the enricher was never on the delivery path, so this now checks the same fact through
    the code that ships.
    """
    from views_postprocessing.contract import gaul_lookup

    version = gaul_lookup.version(_LOOKUP)
    assert version != "unknown", (
        "lookup_version resolved to 'unknown' — the delivery would ship untraceable "
        "provenance (C-60). The lookup's embedded source_provenance is absent or reshaped."
    )
    assert version.startswith(f"{_REGION}@"), f"unexpected lookup_version: {version!r}"


# ── skipif: the full comparison against the producer ─────────────────────────


@_needs_gaul_parquets
def test_lookup_values_match_the_producer_parquets(lookup, gids):
    """C-43, the core forward-check: every value against views-datafactory.

    This is what the deleted #23 diff was for, run forwards against the producer
    instead of backwards against the retired mapper. All 7 GAUL columns, all cells.
    """
    mismatches = {}
    for src, dst in SOURCE_RENAME.items():
        table = pq.read_table(_GAUL_ADMIN / f"{src}.parquet")
        source = dict(
            zip(
                (int(g) for g in table.column("gid").to_pylist()),
                table.column("value").to_pylist(),
            )
        )
        got = lookup.column(dst).to_pylist()
        bad = [
            (int(g), source.get(int(g)), v)
            for g, v in zip(gids, got)
            if source.get(int(g)) != v
        ]
        if bad:
            mismatches[dst] = bad[:5]
    assert not mismatches, (
        f"the committed lookup diverges from the producer's GAUL parquets: {mismatches}. "
        "Rebuild it with scripts/build_gaul_lookup.py against the current datafactory."
    )


@_needs_region_pgids
def test_lookup_gid_set_equals_the_declared_region(gids):
    region = set(json.loads(_REGION_PGIDS.read_text()))
    got = set(int(g) for g in gids)
    assert got == region, (
        f"lookup gid set != {_REGION} region: {len(region - got)} missing, "
        f"{len(got - region)} extra."
    )


@_needs_priogrid_dbf
def test_coordinate_formula_matches_every_priogrid_cell():
    """The committed fixture samples 219 cells; the sibling lets us check all 259,200."""
    import struct

    dbf = _PRIOGRID_DBF
    with dbf.open("rb") as fh:
        header = fh.read(32)
        n_records = struct.unpack("<I", header[4:8])[0]
        header_len = struct.unpack("<H", header[8:10])[0]
        record_len = struct.unpack("<H", header[10:12])[0]
        fh.seek(header_len)
        raw = fh.read(n_records * record_len)

    rows = np.char.decode(np.frombuffer(raw, dtype=f"S{record_len}"))
    gid = np.array([int(r[1:11]) for r in rows], dtype=np.int64)
    truth_x = np.array([float(r[11:35]) for r in rows])
    truth_y = np.array([float(r[35:59]) for r in rows])

    want_x = np.array([xcoord(int(g)) for g in gid])
    want_y = np.array([ycoord(int(g)) for g in gid])
    assert np.abs(want_x - truth_x).max() == 0.0, "xcoord formula diverges across the full grid"
    assert np.abs(want_y - truth_y).max() == 0.0, "ycoord formula diverges across the full grid"


# ── the builder's own invariants must not be vacuous ────────────────────────


def _synthetic_source(n: int = 6) -> pa.Table:
    """A minimal well-formed source table in the producer's column vocabulary.

    Arrow since #90 — ``_load_source`` returns a table with a ``gid`` COLUMN rather than
    a frame with a ``gid`` index, because arrow has no index. The builder's contract with
    this seam is the column vocabulary, which is unchanged.
    """
    return pa.table(
        {
            "gid": pa.array(range(1, n + 1), type=pa.int64()),
            "gaul0_code": pa.array([10] * n, type=pa.int64()),
            "gaul0_name": pa.array(["Country"] * n),
            "gaul1_code": pa.array([20] * n, type=pa.int64()),
            "gaul1_name": pa.array(["Admin1"] * n),
            "gaul2_code": pa.array([30] * n, type=pa.int64()),
            "gaul2_name": pa.array(["Admin2"] * n),
            "iso3_code": pa.array(["ABC"] * n),
        }
    )


#: A resolvable ledger entry, so a synthetic build can reach the invariant block.
#: Keyed on the area-majority dataset because ``_build_with`` builds ``region="all"``,
#: whose DECLARED stamp source is that entry — see ``builder.stamp_dataset``.
_SYNTHETIC_PROVENANCE = {"gaul_admin_area_majority": {"content_digest": "0123456789abcdef"}}


def _build_with(monkeypatch, source, tmp_path, provenance=None):
    """Run the builder against ``source``, bypassing the datafactory entirely.

    ``region="all"`` short-circuits ``_region_gids`` (returns None). Provenance is
    stubbed for the same reason the source is: since C-60 the builder **refuses** a
    build whose ledger yields no digest, so a synthetic run needs a synthetic ledger
    to reach the invariants these tests are about. That refusal is not bypassed —
    it is proven directly by ``test_builder_refuses_a_build_it_cannot_stamp``.
    """
    import scripts.build_gaul_lookup as builder

    monkeypatch.setattr(builder, "_load_source", lambda _df: source)
    monkeypatch.setattr(
        builder, "_provenance",
        lambda _df, **_kw: _SYNTHETIC_PROVENANCE if provenance is None else provenance,
    )
    # The label half of the stamp reads the label files; stubbed for the same reason.
    # Its refusals are proven on real files by the label-stamp tests at the end.
    monkeypatch.setattr(
        builder, "_label_digests",
        lambda _df: {v: "0123456789abcdef" for v in builder.LABEL_VARIABLES},
    )
    return builder.build(Path("/nonexistent"), "all", tmp_path / "lookup.parquet")


def test_builder_rejects_a_duplicate_gid(monkeypatch, tmp_path):
    """C-59: prove the uniqueness guard is not vacuous.

    Note the guard is only *reachable* with ``region="all"``. Under a region filter the
    old pandas build de-duplicated silently via ``Index.intersection`` — an accidental
    protection, not a declared one, which is why the explicit raise still earns its
    place. Since #90 the filter is ``pc.is_in``, which does **not** de-duplicate, so the
    raise is the only thing standing there. See the C-59 narrative.
    """
    import scripts.build_gaul_lookup as builder

    source = _synthetic_source()
    duplicated = pa.concat_tables([source, source.slice(2, 1)])
    with pytest.raises(builder.LookupBuildError, match="duplicate gid"):
        _build_with(monkeypatch, duplicated, tmp_path)


def test_a_sentinel_code_is_dropped_rather_than_shipped(monkeypatch, tmp_path):
    """C-61, tested honestly: the *completeness filter* is what stops ``-1``.

    The raise at the end of ``build()`` is a backstop that ordinary data can never
    reach — the filter at ``build_gaul_lookup.py:125-131`` removes every ``-1`` row
    first. That filter is plain code, so ``python -O`` does not touch it; the C-61
    exposure is therefore narrower than first registered (see the corrected entry).

    What this pins is the behaviour that actually protects FAO: a cell with a
    sentinel code is **excluded from the lookup**, so it later fails loud as an
    *absent* cell rather than shipping as a wrong-but-non-null code.

    The backstop raise is deliberately left untested — reaching it requires stubbing
    pandas internals, and a test that fragile is worse than the invariant it guards.
    """
    source = _synthetic_source()
    codes = source.column("gaul1_code").to_pylist()
    codes[2] = -1
    source = source.set_column(
        source.column_names.index("gaul1_code"), "gaul1_code",
        pa.array(codes, type=pa.int64()),
    )
    result = _build_with(monkeypatch, source, tmp_path)
    assert 3 not in result.column("priogrid_gid").to_pylist(), (
        "the -1 cell must be dropped from the lookup"
    )
    assert result.num_rows == 5


def test_builder_refuses_a_build_with_zero_cells(monkeypatch, tmp_path):
    """Register C-76 — an empty lookup is writable and looks like a result.

    A ``--region`` that filters every cell out, or a join with no overlap across the
    seven sources, produced a zero-row parquet and printed ``cells=0`` as though that
    were an outcome. It failed later and confusingly: ``build_historical_table`` raises
    about *missing geography*, not about an empty lookup, and by then the artifact is
    committed.

    The first draft of the guard did not survive its own test. On an empty table
    ``pa.array([True] * 0)`` infers NULL type, so ``pc.and_`` raised
    ``ArrowNotImplementedError`` in the completeness filter — before the zero-row check
    could say anything. The mask is now typed, and this asserts the refusal is the one a
    human can act on.
    """
    import scripts.build_gaul_lookup as builder

    empty = _synthetic_source(0)
    with pytest.raises(builder.LookupBuildError, match="ZERO cells"):
        _build_with(monkeypatch, empty, tmp_path)


def test_builder_accepts_a_clean_source(monkeypatch, tmp_path):
    """The guards must not reject well-formed input."""
    result = _build_with(monkeypatch, _synthetic_source(), tmp_path)
    assert result.num_rows == 6
    # The nine declared columns in normative order, with the key last — the artifact's
    # shipped shape, which #90 had to preserve exactly while changing what builds it.
    assert result.column_names == METADATA_COLS + ["priogrid_gid"]


def test_coord_dtypes_are_wire_stable(lookup):
    """Codes survive the int64->float64 wire cast losslessly (sidecar/historical §5.1)."""
    for col in CODE_COLS:
        values = lookup.column(col).to_numpy(zero_copy_only=False)
        assert np.all(np.abs(values) < 2**53), (
            f"{col} exceeds exact float64 integer range; the §5.1 float64 wire cast "
            "would silently lose precision."
        )
    for col in COORD_COLS:
        assert lookup.schema.field(col).type == "double", f"{col} must be float64"


# ── the declared build stamp (S5 / #186, register C-60) ─────────────────────

def test_builder_refuses_a_build_it_cannot_stamp(monkeypatch, tmp_path):
    """C-60: an untraceable artifact must fail at BUILD, not degrade at delivery.

    Before this, an unresolvable ledger produced the string ``"unknown"`` in the
    delivery's provenance — silently, in the one field C-15 exists to answer after a
    suspect delivery. The record was still written; it just stopped meaning anything.
    Moving the failure to the build puts it where a human is present to fix it.
    """
    import scripts.build_gaul_lookup as builder

    with pytest.raises(builder.LookupBuildError, match="lookup_version"):
        _build_with(monkeypatch, _synthetic_source(), tmp_path, provenance={})


def test_the_builder_writes_the_declared_version_key(monkeypatch, tmp_path):
    """The producer composes the stamp; nothing downstream reconstructs it."""
    import pyarrow.parquet as pq

    out = tmp_path / "lookup.parquet"
    _build_with(monkeypatch, _synthetic_source(), tmp_path)
    meta = {k.decode(): v.decode() for k, v in (pq.read_metadata(out).metadata or {}).items()}
    assert re.fullmatch(r"all@01234567\+labels@[0-9a-f]{8}", meta["lookup_version"]), (
        "the builder must write a flat, declared lookup_version — "
        "<region>@<digest[:8]>+labels@<label digest[:8]>"
    )
    assert "label_digests" in json.loads(meta["source_provenance"])


def test_the_committed_artifact_declares_its_version():
    """The artifact this repo actually ships, not a synthetic one."""
    from views_postprocessing.contract import gaul_lookup

    stamp = gaul_lookup.version()
    assert re.fullmatch(r"land_gaul@[0-9a-f]{8}\+labels@[0-9a-f]{8}", stamp), (
        f"expected land_gaul@<8-char cell-set digest>+labels@<8-char label digest>, got "
        f"{stamp!r}. A stamp without the labels half cannot tell two label sets on the "
        "same cells apart (views-datafactory v1.24.0 changed 288 labels, no cells)."
    )


def test_the_stamp_source_is_declared_per_region_never_borrowed():
    """C-60, review of #186: the first draft borrowed whatever entry was present.

    ``_provenance`` does not take a region, so ``land_gaul_region`` is in the blob for
    *every* build. A ``land_gaul_region or gaul_admin_area_majority`` fallback would
    therefore have stamped ``--region all`` as ``all@<land_gaul digest>`` — an
    authoritative-looking claim about a global artifact, sourced from one region's
    definition. That is the defect class C-60 exists to close, one level up.
    """
    import scripts.build_gaul_lookup as builder

    assert builder.stamp_dataset("all") == builder.AREA_MAJORITY_DATASET
    assert builder.stamp_dataset("land_gaul") == "land_gaul_region"
    assert builder.stamp_dataset("africa_me_legacy") == "africa_me_legacy_region"

    # A region whose declared entry is absent is REFUSED, not silently substituted —
    # even though another dataset's digest is sitting right there in the blob.
    blob = {"land_gaul_region": {"content_digest": "f74d3b2bdeadbeef"}}
    labels = {v: "0123456789abcdef" for v in builder.LABEL_VARIABLES}
    assert builder._lookup_version("land_gaul", blob, labels).startswith("land_gaul@f74d3b2b+labels@")
    with pytest.raises(builder.LookupBuildError, match="africa_me_legacy_region"):
        builder._lookup_version("africa_me_legacy", blob, labels)


def test_a_short_digest_is_refused_rather_than_truncated_silently():
    """Producer and consumer must agree on what a valid stamp is.

    ``[:8]`` alone would emit ``land_gaul@abcd`` from a 4-char digest — accepted by
    the builder, rejected by ``test_the_committed_artifact_declares_its_version``.
    """
    import scripts.build_gaul_lookup as builder

    with pytest.raises(builder.LookupBuildError, match="at least 8 characters"):
        builder._lookup_version(
            "land_gaul",
            {"land_gaul_region": {"content_digest": "abcd"}},
            {v: "0123456789abcdef" for v in builder.LABEL_VARIABLES},
        )


def test_the_builder_and_the_tests_resolve_the_same_datafactory(monkeypatch):
    """The one thing worth guarding about the deliberate duplication (S7 / #188).

    ``scripts/build_gaul_lookup._resolve_datafactory`` and
    ``tests/conftest.sibling_repo`` are separate on purpose — a script must not import
    from ``tests/``, and their contracts differ (a Path even when absent, versus None).
    Register **C-46** was never about there being two functions; it was about one of
    them being an absolute path to a single machine.

    What must not drift is the **answer**. If the builder wrote an artifact from one
    checkout while these tests verified it against another, the fidelity suite would be
    comparing a lookup to a producer it was not built from — and reporting success.
    """
    import scripts.build_gaul_lookup as builder

    # The FALLBACK is the only place they can diverge — both read $VIEWS_DATAFACTORY
    # first — and it is exercised precisely when no checkout exists. So compare the
    # computed paths unconditionally: gating this on a checkout being present would
    # skip the one case the test is for, and skip it in CI, where it matters most.
    # Assert the fallback UNCONDITIONALLY by removing the override for the duration.
    # This was `if "VIEWS_DATAFACTORY" not in os.environ`, which was correct until CI
    # started setting that variable (2026-08-17) — at which point the branch stopped
    # running in the one place the comment above says it matters most, and the
    # assertion below degenerated into comparing $VIEWS_DATAFACTORY with itself.
    monkeypatch.delenv("VIEWS_DATAFACTORY", raising=False)
    assert builder._resolve_datafactory() == _REPO.parent / "views-datafactory", (
        "the builder's fallback and the tests' fallback resolve different "
        "directories; with no environment override they would disagree silently"
    )
    monkeypatch.undo()

    resolved = sibling_repo("views-datafactory")
    if resolved is None:
        return  # nothing further to compare; the fallback agreement is asserted above
    assert builder._resolve_datafactory().resolve() == resolved.resolve(), (
        "the builder and the tests resolve different views-datafactory checkouts; a "
        "rebuilt artifact would be verified against a producer it was not built from"
    )


# --- the stamp names the LABELS, not only the cells (2026-12-15) ---------------------
#
# views-datafactory v1.24.0 corrected 288 cells' country labels on the same 64,742 cells.
# The stamp's first half is the region ledger digest, computed over the cell-id list, so
# it could not change. These tests pin the second half: it must move when a label moves,
# and the builder must refuse files the ledger does not declare.


def _write_label_dir(root, values_by_var, *, ledger_overrides=None):
    """A minimal datafactory layout: seven label parquets plus their ledger entries.

    The digest is re-derived here from views-datafactory's stated scheme rather than
    imported from the builder, so a builder that drifted from the scheme fails.
    """
    import hashlib

    import scripts.build_gaul_lookup as builder

    gaul = root / "data" / "raw" / "gaul_admin"
    gaul.mkdir(parents=True, exist_ok=True)
    ledger = root / "provenance" / "gaul_admin" / "ingestion_ledger.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for var in builder.LABEL_VARIABLES:
        gids, values = values_by_var[var]
        dtype = pa.string() if var.endswith("_name") or var == "iso3_code" else pa.int32()
        pq.write_table(
            pa.table({"gid": pa.array(gids, pa.int32()), "value": pa.array(values, dtype)}),
            gaul / f"{var}.parquet",
        )
        digest = hashlib.sha256(
            json.dumps(list(zip(gids, values)), sort_keys=True).encode()
        ).hexdigest()[:16]
        digest = (ledger_overrides or {}).get(var, digest)
        if digest is not None:
            lines.append(json.dumps({
                "dataset": "gaul_admin_area_majority", "version": var, "content_digest": digest,
            }))
    ledger.write_text("\n".join(lines) + "\n")


def _labels(**changes):
    gids = [1, 2, 3]
    base = {
        "gaul0_code": [10, 10, 20], "gaul1_code": [100, 100, 200], "gaul2_code": [1000, 1001, 2000],
        "gaul0_name": ["A", "A", "B"], "gaul1_name": ["a1", "a1", "b1"],
        "gaul2_name": ["a11", "a12", "b11"], "iso3_code": ["AAA", "AAA", "BBB"],
    }
    base.update(changes)
    return {var: (gids, vals) for var, vals in base.items()}


def test_the_stamp_changes_when_a_label_changes_on_the_same_cells(tmp_path):
    import scripts.build_gaul_lookup as builder

    blob = {"land_gaul_region": {"content_digest": "f74d3b2bdeadbeef"}}  # same cells
    _write_label_dir(tmp_path / "old", _labels())
    _write_label_dir(
        tmp_path / "new", _labels(gaul0_code=[10, 20, 20], iso3_code=["AAA", "BBB", "BBB"])
    )
    old = builder._lookup_version("land_gaul", blob, builder._label_digests(tmp_path / "old"))
    new = builder._lookup_version("land_gaul", blob, builder._label_digests(tmp_path / "new"))
    assert old.split("+")[0] == new.split("+")[0] == "land_gaul@f74d3b2b"
    assert old != new, "one cell changed country and the stamp did not move"


def test_label_files_the_ledger_does_not_declare_are_refused(tmp_path):
    import scripts.build_gaul_lookup as builder

    _write_label_dir(tmp_path, _labels(), ledger_overrides={"gaul0_code": "4d1450efc7097433"})
    with pytest.raises(builder.LookupBuildError, match="gaul0_code.parquet hashes to"):
        builder._label_digests(tmp_path)


def test_a_label_variable_with_no_ledger_entry_is_refused(tmp_path):
    import scripts.build_gaul_lookup as builder

    _write_label_dir(tmp_path, _labels(), ledger_overrides={"gaul2_name": None})
    with pytest.raises(builder.LookupBuildError, match="'gaul2_name'"):
        builder._label_digests(tmp_path)


@_needs_gaul_parquets
def test_the_label_digest_scheme_reproduces_the_producers_ledger():
    """Positive control on real data: every label file hashes to its last ledger entry."""
    import scripts.build_gaul_lookup as builder

    digests = builder._label_digests(_DATAFACTORY)
    assert set(digests) == set(builder.LABEL_VARIABLES)
