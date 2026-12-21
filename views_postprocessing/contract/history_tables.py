"""Recorded deaths per country and per province, delivered beside the per-cell history (#384).

**Why.** A grid cell carries one country's label. Fighting concentrates in border towns, so
adding up cells by label puts deaths under the wrong country: about 220,000 recorded deaths of
1994 fall under Burundi instead of Rwanda on the corrected labels (views-postprocessing issue
384, comment of 2026-12-16). views-datafactory counts each event for the country and province
its own coordinates lie in (its ADR-058). This module copies those two tables into the delivery.
It cuts and renames; it adds nothing up.

**What a delivery carries** (agreed with views-faoapi on issue 384, 2026-12-16 and 2026-12-18;
a proposal until views-appwrite issue 231 declares it in the seam contract):

- two Parquet files, each in its own store category (``CATEGORIES``), never ``historical``:
  the consumer takes the newest ``historical`` document as the per-cell file;
- each of the three files carries one key-value entry, ``views_history``, holding JSON with
  ``kind``, ``stamp``, ``contract_version``, ``build_commit``, ``source_digest`` and
  ``last_valid_month_id``; the per-cell file's entry also names the two tables by
  ``filename`` and ``sha256``;
- the consumer refuses the three unless they state one build, have the per-cell file's months,
  every place in every month, possible values, and provinces that add up to their country.
  This module refuses the same things before anything is uploaded.
"""

from __future__ import annotations

import hashlib
import io
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from views_postprocessing.contract import historical, reference_set
from views_postprocessing.contract.reference_set import BuildFacts

DECLARATION_KEY = b"views_history"
CATEGORIES = {"country": "historical_country", "admin1": "historical_admin1"}
#: The data factory's death columns (UCDP best estimates) and the delivery's names for them,
#: the names the per-cell file uses.
DEATHS = {"ged_sb_best": "lr_ged_sb", "ged_ns_best": "lr_ged_ns", "ged_os_best": "lr_ged_os"}
#: The data factory refuses to publish unless its provinces add up to their country within this
#: (its index.json, admin1_month.parquet); the columns are 32-bit.
RELATIVE_TOLERANCE = 1e-6
#: The name tables' row for "no administrative unit"; no table row may carry it.
NO_UNIT = -1


class HistoryTablesError(ValueError):
    """The tables cannot be delivered as declared."""


# --- one build ----------------------------------------------------------------------------

def same_build(before: BuildFacts, after: BuildFacts) -> BuildFacts:
    """The store's facts read before and after the per-cell frame was fetched. A difference
    means the data factory published a new build while the frame was read, so the frame may
    hold either."""
    if before != after:
        raise HistoryTablesError(
            f"the data factory's store changed build while the history was read: "
            f"{asdict(before)} before, {asdict(after)} after. Run the delivery again."
        )
    return before


def assert_one_build(store: BuildFacts, files: dict[str, bytes]) -> None:
    """The store, ``index.json`` and the province table's own metadata name one build, and
    both tables' last complete month of recorded deaths is the store's."""
    index = json.loads(files[reference_set.INDEX])
    admin1_meta = pq.read_metadata(io.BytesIO(files[reference_set.ADMIN1_TABLE])).metadata or {}
    sources = {
        "index.json": {k: index.get(k) for k in ("contract_version", "build_commit", "source_digest")},
        reference_set.ADMIN1_TABLE: {
            k: (admin1_meta.get(k.encode()) or b"").decode() or None
            for k in ("contract_version", "build_commit", "source_digest")
        },
    }
    expected = {k: getattr(store, k) for k in ("contract_version", "build_commit", "source_digest")}
    problems = [f"{where} says {facts}" for where, facts in sources.items() if facts != expected]
    for table in (reference_set.COUNTRY_TABLE, reference_set.ADMIN1_TABLE):
        try:
            last = index["files"][table]["sources"]["ucdp"]["last_valid_month_id"]
        except (KeyError, TypeError):
            last = None
        if last != store.last_valid_month_id:
            problems.append(f"index.json gives {table} the last complete month {last}")
    if problems:
        raise HistoryTablesError(
            f"the reference set is not of the store's build ({expected}, last complete month "
            f"{store.last_valid_month_id}): {'; '.join(problems)}. The data factory may be "
            "publishing; run the delivery again once it has finished."
        )


def delivered_months(per_cell_months, store: BuildFacts) -> range:
    """The months every file carries: the per-cell file's, which must be contiguous and end in
    the store's last complete month."""
    months = np.unique(np.asarray(per_cell_months, dtype=np.int64))
    if months.size == 0:
        raise HistoryTablesError("the per-cell history has no months")
    first, last = int(months[0]), int(months[-1])
    if months.size != last - first + 1:
        raise HistoryTablesError(f"the per-cell history's months {first}-{last} have gaps")
    if last != store.last_valid_month_id:
        raise HistoryTablesError(
            f"the per-cell history ends in month {last}, and the store's last complete month "
            f"is {store.last_valid_month_id}"
        )
    return range(first, last + 1)


# --- the two tables -----------------------------------------------------------------------

def _names(data: bytes, code: str, columns: dict[str, str]) -> pa.Table:
    """A name table, codes as float64, names as plain strings, renamed to the delivery's names.
    Empty strings stay empty strings: they are read as text, never as missing values."""
    table = pacsv.read_csv(
        io.BytesIO(data),
        convert_options=pacsv.ConvertOptions(
            column_types={code: pa.int64(), **{c: pa.string() for c in columns}},
            strings_can_be_null=False,
        ),
    )
    table = table.filter(pc.not_equal(table[code], NO_UNIT))
    return pa.table({columns.get(n, n): table[n] for n in (code, *columns)})


def _join_names(table: pa.Table, key: str, names: pa.Table, kind: str) -> pa.Table:
    """``table`` with ``names``' columns, matched on ``key``. Every code must have a name row:
    the name tables list every unit (index.json)."""
    codes = names[key].to_numpy()
    if len(np.unique(codes)) != len(codes):
        raise HistoryTablesError(f"the {kind} name table gives a code twice")
    position = pc.index_in(table[key], value_set=names[key])
    if position.null_count:
        absent = pc.unique(pc.filter(table[key], pc.is_null(position))).to_pylist()
        raise HistoryTablesError(f"{len(absent)} {kind} codes have no name row, e.g. {absent[:5]}")
    for column in names.column_names:
        if column != key:
            table = table.append_column(column, names[column].take(position))
    return table


def _cut(table: pa.Table, months: range) -> pa.Table:
    month = table["month_id"]
    keep = pc.and_(pc.greater_equal(month, months.start), pc.less_equal(month, months.stop - 1))
    return table.filter(keep)


def build_country_table(files: dict[str, bytes], months: range) -> pa.Table:
    """Recorded deaths per country and month, cut to ``months``, in the delivery's names."""
    raw = pacsv.read_csv(
        io.BytesIO(files[reference_set.COUNTRY_TABLE]),
        convert_options=pacsv.ConvertOptions(
            include_columns=["month_id", "country_id", *DEATHS],
            column_types={"month_id": pa.int64(), "country_id": pa.int64(),
                          **{c: pa.float64() for c in DEATHS}},
        ),
    )
    raw = _cut(raw, months)
    table = pa.table({
        "month_id": raw["month_id"],
        # country_id in this file is GAUL's country code (index.json, country_id_is).
        "admin1_gaul0_code": raw["country_id"].cast(pa.float64()),
        **{ours: raw[theirs] for theirs, ours in DEATHS.items()},
    })
    names = _names(files[reference_set.COUNTRY_NAMES], "gaul0_code",
                   {"gaul0_name": "admin1_gaul0_name", "iso3": "country_iso_a3"})
    names = names.set_column(0, "admin1_gaul0_code", names["gaul0_code"].cast(pa.float64()))
    return _join_names(table, "admin1_gaul0_code", names, "country")


def build_admin1_table(files: dict[str, bytes], months: range) -> pa.Table:
    """Recorded deaths per province and month, cut to ``months``, in the delivery's names."""
    raw = pq.read_table(io.BytesIO(files[reference_set.ADMIN1_TABLE]),
                        columns=["month_id", "gaul1_code", "gaul0_code", *DEATHS])
    raw = _cut(raw, months)
    table = pa.table({
        "month_id": raw["month_id"].cast(pa.int64()),
        "admin1_gaul1_code": raw["gaul1_code"].cast(pa.float64()),
        "admin1_gaul0_code": raw["gaul0_code"].cast(pa.float64()),
        **{ours: raw[theirs].cast(pa.float64()) for theirs, ours in DEATHS.items()},
    })
    provinces = _names(files[reference_set.ADMIN1_NAMES], "gaul1_code",
                       {"gaul1_name": "admin1_gaul1_name"})
    provinces = provinces.set_column(0, "admin1_gaul1_code", provinces["gaul1_code"].cast(pa.float64()))
    table = _join_names(table, "admin1_gaul1_code", provinces, "province")
    countries = _names(files[reference_set.COUNTRY_NAMES], "gaul0_code",
                       {"gaul0_name": "admin1_gaul0_name", "iso3": "country_iso_a3"})
    countries = countries.set_column(0, "admin1_gaul0_code", countries["gaul0_code"].cast(pa.float64()))
    return _join_names(table, "admin1_gaul0_code", countries, "country")


# --- what the consumer will refuse, refused here first ------------------------------------

def _dense(table: pa.Table, unit: str, months: range, kind: str, units_listed: int) -> None:
    """Every unit the data factory lists, in every month, once."""
    for key in ("month_id", unit):
        if table[key].null_count or not np.isfinite(table[key].to_numpy(zero_copy_only=False)).all():
            raise HistoryTablesError(f"the {kind} table has rows without a {key}")
    month = table["month_id"].to_numpy()
    code = table[unit].to_numpy()
    present = set(np.unique(month).tolist())
    if present != set(months):
        raise HistoryTablesError(
            f"the {kind} table's months are {min(present, default=None)}-{max(present, default=None)} "
            f"({len(present)}), not {months.start}-{months.stop - 1}"
        )
    units = np.unique(code)
    if len(units) != units_listed:
        raise HistoryTablesError(
            f"the {kind} table has {len(units)} places; the data factory lists {units_listed}"
        )
    pairs = np.unique(np.column_stack([month, code]), axis=0)
    if len(pairs) != len(table) or len(table) != len(months) * len(units):
        raise HistoryTablesError(
            f"the {kind} table has {len(table)} rows for {len(pairs)} place-months; every one of "
            f"{len(units)} places in each of {len(months)} months, once, is {len(months) * len(units)}"
        )


def _possible(table: pa.Table, kind: str) -> None:
    for column in DEATHS.values():
        values = table[column].to_numpy(zero_copy_only=False)
        if not np.isfinite(values).all() or (values < 0).any():
            raise HistoryTablesError(f"the {kind} table has missing, infinite or negative {column}")


def check(country: pa.Table, admin1: pa.Table, months: range, files: dict[str, bytes]) -> None:
    """Raise unless the two tables are what the consumer accepts (views-faoapi gate checks,
    issue 384 items 4 and 7)."""
    n_countries = _names(files[reference_set.COUNTRY_NAMES], "gaul0_code", {}).num_rows
    n_provinces = _names(files[reference_set.ADMIN1_NAMES], "gaul1_code", {}).num_rows
    _dense(country, "admin1_gaul0_code", months, "country", n_countries)
    _dense(admin1, "admin1_gaul1_code", months, "province", n_provinces)
    _possible(country, "country")
    _possible(admin1, "province")

    # A province code is unique worldwide: the consumer keys provinces on it alone.
    pairs = np.unique(np.column_stack([admin1["admin1_gaul1_code"].to_numpy(),
                                       admin1["admin1_gaul0_code"].to_numpy()]), axis=0)
    if len(np.unique(pairs[:, 0])) != len(pairs):
        raise HistoryTablesError("a province code lies under two countries")

    # Provinces add up to their country, per month; a missing side counts as zero.
    keys = [np.column_stack([t["month_id"].to_numpy(), t["admin1_gaul0_code"].to_numpy()])
            for t in (admin1, country)]
    every, where = np.unique(np.concatenate(keys), axis=0, return_inverse=True)
    where = where.ravel()
    of_provinces, of_countries = where[:len(keys[0])], where[len(keys[0]):]
    for column in DEATHS.values():
        provinces = np.bincount(of_provinces, weights=admin1[column].to_numpy(), minlength=len(every))
        countries = np.bincount(of_countries, weights=country[column].to_numpy(), minlength=len(every))
        off = np.abs(provinces - countries) > RELATIVE_TOLERANCE * np.maximum(1.0, np.abs(countries))
        if off.any():
            examples = [f"month {int(m)} country {c:g}" for m, c in every[off][:5]]
            raise HistoryTablesError(
                f"in {int(off.sum())} country-months the provinces' {column} do not add up to "
                f"the country's, e.g. {examples}"
            )


# --- declaration and files ----------------------------------------------------------------

def declaration(kind: str, facts: BuildFacts, stamp: str, tables: dict | None = None) -> dict:
    """The ``views_history`` entry of one file. Every fact has the same JSON type in all three
    files: the consumer compares them by their JSON text, and the month as an integer."""
    entry = {
        "kind": kind,
        "stamp": stamp,
        "contract_version": facts.contract_version,
        "build_commit": facts.build_commit,
        "source_digest": facts.source_digest,
        "last_valid_month_id": int(facts.last_valid_month_id),
    }
    if tables is not None:
        entry["tables"] = tables
    return entry


def with_declaration(table: pa.Table, entry: dict) -> pa.Table:
    """``table`` carrying ``entry`` under ``DECLARATION_KEY``, beside its other metadata."""
    metadata = dict(table.schema.metadata or {})
    metadata[DECLARATION_KEY] = json.dumps(entry, sort_keys=True).encode()
    return table.replace_schema_metadata(metadata)


def filename(kind: str, timestamp: str) -> str:
    return f"{CATEGORIES[kind]}_{timestamp}.parquet"


def write(table: pa.Table, path: Path, entry: dict) -> str:
    """Write ``table`` with its declaration; return the SHA-256 of the bytes written."""
    path = Path(path)
    pq.write_table(with_declaration(table, entry), path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- the three history files of one delivery ---------------------------------------------

@dataclass(frozen=True)
class StagedHistory:
    """The per-cell history and its two tables, written and checked, not yet uploaded."""

    directory: Path
    historical: str
    tables: dict  # kind -> {"filename": ..., "sha256": ...}, as the per-cell file declares
    months: range
    facts: BuildFacts

    def table_description(self, kind: str) -> str:
        """The store document's description of a table (the field holds 255 characters)."""
        return (f"recorded deaths per {kind}, counted by event coordinates; views-datafactory "
                f"{self.facts.build_commit[:8]}; months {self.months.start}-{self.months.stop - 1}")


def stage(directory, per_cell: pa.Table, *, facts: BuildFacts | None, files: dict[str, bytes],
          stamp: str, timestamp: str) -> StagedHistory:
    """Write the two tables and the per-cell file into ``directory``, every one declared.

    ``per_cell`` is the built per-cell history; ``facts`` the store build it was read from;
    ``files`` the reference set (``reference_set.fetch``); ``stamp`` the lookup stamp the
    delivery traces by. Everything the consumer would refuse is refused here, before a file
    is written, so a delivery is staged whole or not at all.
    """
    if facts is None:
        raise HistoryTablesError("no store build facts: the history was not read from a store")
    directory = Path(directory)
    months = delivered_months(per_cell.column("month_id").to_numpy(), facts)
    assert_one_build(facts, files)
    tables = {"country": build_country_table(files, months),
              "admin1": build_admin1_table(files, months)}
    check(tables["country"], tables["admin1"], months, files)

    declared = {}
    for kind, table in tables.items():
        name = filename(kind, timestamp)
        declared[kind] = {"filename": name,
                          "sha256": write(table, directory / name, declaration(kind, facts, stamp))}
    historical_name = f"historical_dataset_{timestamp}.parquet"
    historical.write_historical_artifact(
        with_declaration(per_cell, declaration("pgm", facts, stamp, declared)),
        directory / historical_name,
    )
    return StagedHistory(directory, historical_name, declared, months, facts)


def upload(store, staged: StagedHistory, *, name: str, targets: list, description: str):
    """Upload the tables, then the per-cell file. Returns the per-cell file's id and a record
    of every object uploaded, for the read-back (``delivery/findability``).

    Order: views-faoapi finds the tables through the per-cell file's declaration, so a stored
    per-cell file must never name a table that is not there yet.
    """
    objects = []
    for kind, declared in staged.tables.items():
        category = CATEGORIES[kind]
        file_id = store.upload(
            staged.directory / declared["filename"], filename=declared["filename"], name=name,
            doc_type="model", category=category, loa=kind, targets=list(DEATHS.values()),
            description=staged.table_description(kind),
        )
        objects.append({"name": declared["filename"], "file_id": file_id,
                        "doc_type": "model", "category": category})
    file_id = store.upload(
        staged.directory / staged.historical, filename=staged.historical, name=name,
        doc_type="model", category="historical", loa="pgm", targets=targets,
        description=description,
    )
    objects.append({"name": staged.historical, "file_id": file_id,
                    "doc_type": "model", "category": "historical"})
    return file_id, objects


def refuse_unless_store_accepts(file_metadata) -> None:
    """Raise unless the store's metadata class (pipeline-core's ``FileMetadata``, injected)
    accepts both tables' categories.

    pipeline-core 3.6.0 refuses every category but ``forecast`` and ``historical``, and only
    at the upload itself, after the forecast is stored. Asked before the first upload, the
    refusal stops the delivery whole. Remove when the pinned pipeline-core accepts them.
    """
    for category in CATEGORIES.values():
        try:
            file_metadata(loa="probe", name="probe", type="model", targets=[],
                          description=None, category=category)
        except ValueError as exc:
            raise HistoryTablesError(
                f"the installed views-pipeline-core refuses uploads in category {category!r} "
                f"({exc}); the death tables cannot be delivered with it. Nothing was uploaded."
            ) from exc
