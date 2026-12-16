"""The declared exception cells in the GAUL lookup (#385).

Four border cells are labelled by where their recorded deaths happen, not by GAUL's
area rule: a decision, frozen in ``views_postprocessing/data/gaul_lookup_exceptions.csv``
and applied by ``scripts/apply_lookup_exceptions.py``. These tests pin three things
about the artifact this repository ships, and the refusals of the step that makes it:

1. the stamp names exactly the exceptions file in the repository, so editing the list
   without rebuilding the lookup is caught;
2. each exception cell carries all seven labels of its declared source cell, so no
   label combination exists that no real cell has;
3. nothing else changed: putting the recorded "before" values back reproduces the
   declared digest of the base. A companion test proves that check can see one
   stray cell.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
from pathlib import Path

import pyarrow as pa
import pytest

from views_postprocessing.contract import gaul_lookup
from views_postprocessing.contract.gaul_schema import CODE_COLS, NAME_COLS

_ROOT = Path(__file__).resolve().parent.parent
_CSV = _ROOT / "views_postprocessing" / "data" / "gaul_lookup_exceptions.csv"
_LABELS = sorted([*CODE_COLS, *NAME_COLS])

_spec = importlib.util.spec_from_file_location(
    "apply_lookup_exceptions", _ROOT / "scripts" / "apply_lookup_exceptions.py"
)
apply_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apply_mod)


@pytest.fixture(scope="module")
def shipped() -> pa.Table:
    return gaul_lookup.load()


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    return list(csv.DictReader(_CSV.read_text().splitlines()))


def _labels_digest(table: pa.Table) -> str:
    """Re-derived here, not imported: sha256 over sorted (gid, seven labels) rows."""
    cols = [table.column(c).to_pylist() for c in ("priogrid_gid", *_LABELS)]
    return hashlib.sha256(json.dumps(sorted(zip(*cols))).encode()).hexdigest()[:16]


def _restore_base(table: pa.Table) -> pa.Table:
    applied = json.loads(table.schema.metadata[b"exceptions_applied"])
    position = {int(g): i for i, g in enumerate(table.column("priogrid_gid").to_pylist())}
    for col in _LABELS:
        values = table.column(col).to_pylist()
        for change in applied:
            values[position[change["priogrid_gid"]]] = change["before"][col]
        field = table.schema.field(col)
        table = table.set_column(table.schema.get_field_index(col), field, pa.array(values, field.type))
    return table


# ── the shipped artifact ─────────────────────────────────────────────────────


def test_the_seven_label_fields_are_exactly_the_contracts_codes_and_names():
    assert len(apply_mod.LABEL_COLS) == 7
    assert sorted(apply_mod.LABEL_COLS) == _LABELS


def test_the_stamp_names_the_exceptions_file_in_the_repository():
    """Editing the list without rebuilding the lookup must fail here."""
    stamp = gaul_lookup.version()
    expected = hashlib.sha256(_CSV.read_bytes()).hexdigest()[:8]
    assert stamp.endswith(f"+exceptions@{expected}"), (
        f"the lookup's stamp {stamp!r} does not name the exceptions file as it is now "
        f"(digest {expected}). Rebuild: python scripts/apply_lookup_exceptions.py --base <lookup as built>."
    )


def test_the_applied_cells_are_exactly_the_declared_list(shipped, rows):
    applied = json.loads(shipped.schema.metadata[b"exceptions_applied"])
    assert sorted(c["priogrid_gid"] for c in applied) == sorted(int(r["priogrid_gid"]) for r in rows)
    assert {c["priogrid_gid"]: c["source_cell"] for c in applied} == {
        int(r["priogrid_gid"]): int(r["source_cell"]) for r in rows
    }


def test_each_exception_cell_carries_all_seven_labels_of_its_source_cell(shipped, rows):
    t = {c: shipped.column(c).to_pylist() for c in ("priogrid_gid", *_LABELS)}
    position = {int(g): i for i, g in enumerate(t["priogrid_gid"])}
    for r in rows:
        cell, source = position[int(r["priogrid_gid"])], position[int(r["source_cell"])]
        for col in _LABELS:
            assert t[col][cell] == t[col][source], (r["priogrid_gid"], col)


def test_each_exception_cell_was_built_with_the_label_the_list_declares(shipped, rows):
    applied = {c["priogrid_gid"]: c for c in json.loads(shipped.schema.metadata[b"exceptions_applied"])}
    for r in rows:
        before = applied[int(r["priogrid_gid"])]["before"]
        assert before["country_iso_a3"] == r["as_built_country_iso_a3"]
        assert int(before["admin1_gaul1_code"]) == int(r["as_built_admin1_gaul1_code"])


def test_nothing_but_the_listed_cells_differs_from_the_declared_base(shipped):
    meta = shipped.schema.metadata
    assert _labels_digest(_restore_base(shipped)) == meta[b"exceptions_base_label_digest"].decode()
    assert gaul_lookup.version().startswith(meta[b"exceptions_base_lookup_version"].decode() + "+exceptions@")


def test_the_base_check_can_see_one_stray_cell(shipped):
    """Positive control for the test above: one extra changed cell breaks the digest."""
    restored = _restore_base(shipped)
    col = "country_iso_a3"
    values = restored.column(col).to_pylist()
    values[0] = "XXX"
    field = restored.schema.field(col)
    stray = restored.set_column(restored.schema.get_field_index(col), field, pa.array(values, field.type))
    assert _labels_digest(stray) != shipped.schema.metadata[b"exceptions_base_label_digest"].decode()


# ── the step's refusals ──────────────────────────────────────────────────────


def _base(tmp_path) -> pa.Table:
    """A five-cell base: two countries, enough for a source cell and a target."""
    t = pa.table({
        "priogrid_gid": pa.array([1, 2, 3, 4, 5], pa.int64()),
        "country_iso_a3": ["AAA", "AAA", "BBB", "BBB", "BBB"],
        "admin1_gaul1_code": pa.array([11.0, 11.0, 21.0, 21.0, 22.0]),
        "admin1_gaul1_name": ["a1", "a1", "b1", "b1", "b2"],
        "admin1_gaul0_code": pa.array([1.0, 1.0, 2.0, 2.0, 2.0]),
        "admin1_gaul0_name": ["A", "A", "B", "B", "B"],
        "admin2_gaul2_code": pa.array([111.0, 112.0, 211.0, 212.0, 221.0]),
        "admin2_gaul2_name": ["a11", "a12", "b11", "b12", "b21"],
    })
    return t.replace_schema_metadata({b"lookup_version": b"land_gaul@01234567"})


_HEADER = ",".join(apply_mod.REQUIRED_FIELDS)


def _csv(*lines: str) -> bytes:
    return "\n".join([_HEADER, *lines]).encode()


_OK = "2,AAA,11,3,B / b1,reason,1 of 1,window,2026-12-16,#385"


def test_a_clean_list_changes_exactly_its_cells(tmp_path):
    out = apply_mod.apply(_base(tmp_path), _csv(_OK))
    assert out.column("country_iso_a3").to_pylist() == ["AAA", "BBB", "BBB", "BBB", "BBB"]
    assert out.column("admin2_gaul2_name").to_pylist() == ["a11", "b11", "b11", "b12", "b21"]
    stamp = out.schema.metadata[b"lookup_version"].decode()
    assert stamp == f"land_gaul@01234567+exceptions@{hashlib.sha256(_csv(_OK)).hexdigest()[:8]}"


def test_exceptions_are_never_applied_twice(tmp_path):
    once = apply_mod.apply(_base(tmp_path), _csv(_OK))
    with pytest.raises(apply_mod.ExceptionsError, match="already carries exceptions"):
        apply_mod.apply(once, _csv(_OK))


def test_a_changed_base_label_stops_the_build(tmp_path):
    """An upstream relabel must force a decision, not pass silently."""
    with pytest.raises(apply_mod.ExceptionsError, match="base changed under the list"):
        apply_mod.apply(_base(tmp_path), _csv("2,ZZZ,11,3,B / b1,reason,1 of 1,window,2026-12-16,#385"))


def test_a_missing_source_cell_is_refused(tmp_path):
    with pytest.raises(apply_mod.ExceptionsError, match="not in the base"):
        apply_mod.apply(_base(tmp_path), _csv("2,AAA,11,99,B / b1,reason,1 of 1,window,2026-12-16,#385"))


def test_a_source_cell_that_is_itself_an_exception_is_refused(tmp_path):
    with pytest.raises(apply_mod.ExceptionsError, match="itself an exception"):
        apply_mod.apply(_base(tmp_path), _csv(
            "2,AAA,11,3,B / b1,reason,1 of 1,window,2026-12-16,#385",
            "3,BBB,21,1,A / a1,reason,1 of 1,window,2026-12-16,#385",
        ))


def test_an_empty_field_is_refused(tmp_path):
    with pytest.raises(apply_mod.ExceptionsError, match="empty"):
        apply_mod.apply(_base(tmp_path), _csv("2,AAA,11,3,B / b1,,1 of 1,window,2026-12-16,#385"))


def test_a_cell_listed_twice_is_refused(tmp_path):
    with pytest.raises(apply_mod.ExceptionsError, match="listed twice"):
        apply_mod.apply(_base(tmp_path), _csv(_OK, _OK))


def test_a_base_without_a_stamp_is_refused(tmp_path):
    with pytest.raises(apply_mod.ExceptionsError, match="declares no"):
        apply_mod.apply(_base(tmp_path).replace_schema_metadata({}), _csv(_OK))
