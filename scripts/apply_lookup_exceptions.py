"""Apply the declared exception cells to a GAUL lookup (#385).

A few border cells are labelled by where their recorded deaths happen, not by the
GAUL area rule the rest of the lookup follows. The list is DECLARED in
``views_postprocessing/data/gaul_lookup_exceptions.csv`` and frozen: it changes only
by a decision recorded on an issue, never by recomputing shares at build time
(geography must not move whenever history does). The file holds the decision only.
The measured shares of deaths that justify it are evidence, and live in
``docs/fao_exception_cells.md``: a better measurement updates the document without
changing the lookup's identity.

For each listed cell, all seven label fields (three GAUL codes, three GAUL names,
ISO3) are copied from ``source_cell``, a real cell of the target unit, so the lookup
never holds a combination no real cell has. Note what that means for the district:
the exception cell takes its donor's district, which is not the district covering it.

Refuses, rather than writing a half-valid artifact, when:
- the base already carries exceptions (they would be applied twice);
- a listed cell or its source cell is not in the base;
- a listed cell's base label is not the declared "as built" label. An upstream
  relabel then stops the build and forces a decision instead of passing silently.

The output stamp is ``<base stamp>+exceptions@<first 8 hex of sha256(csv bytes)>``,
and the metadata records the base stamp, the base's label digest, and every change
made (before and after, all seven fields), so the base is reconstructible from the
artifact alone.

Usage:
    python scripts/apply_lookup_exceptions.py --base <base lookup.parquet> \
        [--exceptions views_postprocessing/data/gaul_lookup_exceptions.csv] \
        [--out views_postprocessing/data/gaul_lookup.parquet]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from views_postprocessing.contract.gaul_lookup import VERSION_KEY
from views_postprocessing.contract.gaul_schema import CODE_COLS, NAME_COLS

#: The seven label fields an exception replaces, all of them, always together.
LABEL_COLS: tuple[str, ...] = tuple(sorted([*CODE_COLS, *NAME_COLS]))
EXCEPTIONS_PATH = Path("views_postprocessing/data/gaul_lookup_exceptions.csv")
STAMP_SEPARATOR = "+exceptions@"
DIGEST_CHARS = 8
REQUIRED_FIELDS = (
    "priogrid_gid", "as_built_country_iso_a3", "as_built_admin1_gaul1_code",
    "source_cell", "target", "reason", "decided_on", "issue",
)


class ExceptionsError(ValueError):
    """The exceptions cannot be applied as declared."""


def exceptions_digest(csv_bytes: bytes) -> str:
    return hashlib.sha256(csv_bytes).hexdigest()[:DIGEST_CHARS]


def label_content_digest(table: pa.Table) -> str:
    """sha256 over the sorted (gid, seven label fields) rows: the labels' identity."""
    cols = {c: table.column(c).to_pylist() for c in ("priogrid_gid", *LABEL_COLS)}
    rows = sorted(zip(*(cols[c] for c in ("priogrid_gid", *LABEL_COLS))))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()[:16]


def read_exceptions(csv_bytes: bytes) -> list[dict]:
    rows = list(csv.DictReader(csv_bytes.decode().splitlines()))
    if not rows:
        raise ExceptionsError("the exceptions file lists no cells; delete it instead.")
    for row in rows:
        missing = [f for f in REQUIRED_FIELDS if not (row.get(f) or "").strip()]
        if missing:
            raise ExceptionsError(f"exception row {row!r} leaves {missing} empty.")
    gids = [int(r["priogrid_gid"]) for r in rows]
    if len(set(gids)) != len(gids):
        raise ExceptionsError(f"a cell is listed twice: {sorted(gids)}")
    return rows


def apply(base: pa.Table, csv_bytes: bytes) -> pa.Table:
    """The base lookup with the declared exceptions applied and stamped."""
    meta = dict(base.schema.metadata or {})
    base_stamp = meta.get(VERSION_KEY.encode(), b"").decode()
    if not base_stamp:
        raise ExceptionsError(f"the base lookup declares no {VERSION_KEY!r}.")
    if STAMP_SEPARATOR in base_stamp:
        raise ExceptionsError(
            f"the base lookup already carries exceptions ({base_stamp!r}); apply them "
            "to the lookup as built, not to its output."
        )
    rows = read_exceptions(csv_bytes)
    gids = base.column("priogrid_gid").to_pylist()
    index = {int(g): i for i, g in enumerate(gids)}
    labels = {c: base.column(c).to_pylist() for c in LABEL_COLS}

    changes = []
    for row in rows:
        gid, source = int(row["priogrid_gid"]), int(row["source_cell"])
        for cell in (gid, source):
            if cell not in index:
                raise ExceptionsError(f"cell {cell} (row {gid}) is not in the base lookup.")
        if source in {int(r["priogrid_gid"]) for r in rows}:
            raise ExceptionsError(f"source cell {source} is itself an exception cell.")
        i, j = index[gid], index[source]
        built_iso3 = labels["country_iso_a3"][i]
        built_gaul1 = labels["admin1_gaul1_code"][i]
        if built_iso3 != row["as_built_country_iso_a3"] or int(built_gaul1) != int(
            row["as_built_admin1_gaul1_code"]
        ):
            raise ExceptionsError(
                f"cell {gid} is labelled {built_iso3}/{built_gaul1} in the base, but the "
                f"exceptions file declares it was {row['as_built_country_iso_a3']}/"
                f"{row['as_built_admin1_gaul1_code']}. The base changed under the list: "
                "decide whether the exception still holds and update the file by decision "
                f"({row['issue']})."
            )
        before = {c: labels[c][i] for c in LABEL_COLS}
        after = {c: labels[c][j] for c in LABEL_COLS}
        for c in LABEL_COLS:
            labels[c][i] = labels[c][j]
        changes.append({"priogrid_gid": gid, "source_cell": source,
                        "before": before, "after": after, "issue": row["issue"]})

    out = base
    for c in LABEL_COLS:
        pos = out.schema.get_field_index(c)
        out = out.set_column(pos, out.schema.field(c), pa.array(labels[c], out.schema.field(c).type))
    meta[VERSION_KEY.encode()] = (
        f"{base_stamp}{STAMP_SEPARATOR}{exceptions_digest(csv_bytes)}".encode()
    )
    meta[b"exceptions_base_lookup_version"] = base_stamp.encode()
    meta[b"exceptions_base_label_digest"] = label_content_digest(base).encode()
    meta[b"exceptions_applied"] = json.dumps(changes).encode()
    return out.replace_schema_metadata(meta)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--exceptions", type=Path, default=EXCEPTIONS_PATH)
    ap.add_argument("--out", type=Path, default=Path("views_postprocessing/data/gaul_lookup.parquet"))
    args = ap.parse_args()
    table = apply(pq.read_table(args.base), args.exceptions.read_bytes())
    pq.write_table(table, args.out)
    print(f"wrote {args.out}: {table.schema.metadata[VERSION_KEY.encode()].decode()}")


if __name__ == "__main__":
    main()
