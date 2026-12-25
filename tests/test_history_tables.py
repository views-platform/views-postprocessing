"""The two death tables delivered beside the per-cell history (#384).

Built from a small synthetic reference set laid out as views-datafactory serves it: the
country table as CSV, the province table as Parquet with its build in the file metadata,
two name tables with their ``-1`` "no unit" row, and ``index.json``. Every refusal test
starts from the same files the first test proves are accepted, so a refusal is caused by
the one change it makes and not by a fixture the check could never pass.
"""

import ast
import hashlib
import io
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from views_postprocessing.contract import history_tables as ht
from views_postprocessing.contract import reference_set as rs
from views_postprocessing.contract.reference_set import BuildFacts

FACTS = BuildFacts(contract_version="1.4.0", build_commit="c" * 40,
                   source_digest="d" * 16, last_valid_month_id=124)
DELIVERED = range(121, 125)
ALL_MONTHS = range(109, 127)  # served: from 1989, and zero-filled past the cut
#: province -> country; country 30 has events and no cell, as some do.
PROVINCES = {101: 10, 102: 10, 201: 20, 301: 30}
COUNTRIES = {10: ("Alpha", "AAA"), 20: ("Beta", "BBB"), 30: ("Gamma", "CCC")}


def _deaths(month, province):
    """Deterministic, distinct, zero after the cut as the data factory's are."""
    if month > FACTS.last_valid_month_id:
        return (0.0, 0.0, 0.0)
    base = float(month * 1000 + province)
    return (base, base / 2, float(province % 7))


def _admin1_rows():
    return [(m, p, c, *_deaths(m, p)) for m in ALL_MONTHS for p, c in PROVINCES.items()]


def _files(*, admin1_rows=None, index_patch=None, admin1_meta=None, country_rows=None):
    admin1_rows = _admin1_rows() if admin1_rows is None else admin1_rows
    columns = list(zip(*admin1_rows))
    admin1 = pa.table({
        "month_id": pa.array(columns[0], pa.int32()),
        "gaul1_code": pa.array(columns[1], pa.int32()),
        "gaul0_code": pa.array(columns[2], pa.int32()),
        "ged_sb_count": pa.array([1.0] * len(admin1_rows), pa.float32()),
        "ged_sb_best": pa.array(columns[3], pa.float32()),
        "ged_ns_best": pa.array(columns[4], pa.float32()),
        "ged_os_best": pa.array(columns[5], pa.float32()),
    })
    meta = {"contract_version": FACTS.contract_version, "build_commit": FACTS.build_commit,
            "source_digest": FACTS.source_digest, **(admin1_meta or {})}
    admin1 = admin1.replace_schema_metadata({k.encode(): v.encode() for k, v in meta.items()})
    buf = io.BytesIO()
    pq.write_table(admin1, buf)

    if country_rows is None:
        totals = {}
        for m, p, c, sb, ns, os_ in admin1_rows:
            t = totals.setdefault((m, c), [0.0, 0.0, 0.0])
            t[0] += sb
            t[1] += ns
            t[2] += os_
        country_rows = [(m, c, *t) for (m, c), t in sorted(totals.items())]
    csv = "month_id,country_id,ged_sb_count,ged_sb_best,ged_ns_count,ged_ns_best,ged_os_count,ged_os_best,vdem_x\n"
    csv += "".join(f"{m},{c},1,{sb!r},1,{ns!r},1,{os_!r},0.5\n" for m, c, sb, ns, os_ in country_rows)

    index = {
        "contract_version": FACTS.contract_version, "build_commit": FACTS.build_commit,
        "source_digest": FACTS.source_digest, "last_valid_month_id": FACTS.last_valid_month_id,
        "files": {name: {"sources": {"ucdp": {"last_valid_month_id": FACTS.last_valid_month_id}}}
                  for name in (rs.COUNTRY_TABLE, rs.ADMIN1_TABLE)},
    }
    for path, value in (index_patch or {}).items():
        node = index
        *head, last = path
        for key in head:
            node = node[key]
        node[last] = value
    countries = "gaul0_code,gaul0_name,iso3\n-1,,\n" + "".join(
        f"{c},{n},{i}\n" for c, (n, i) in COUNTRIES.items())
    provinces = "gaul1_code,gaul1_name\n-1,\n" + "".join(f"{p},P{p}\n" for p in PROVINCES)
    return {
        rs.INDEX: json.dumps(index).encode(),
        rs.COUNTRY_TABLE: csv.encode(),
        rs.ADMIN1_TABLE: buf.getvalue(),
        rs.COUNTRY_NAMES: countries.encode(),
        rs.ADMIN1_NAMES: provinces.encode(),
    }


def _build(files):
    return ht.build_country_table(files, DELIVERED), ht.build_admin1_table(files, DELIVERED)


# --- what is delivered ----------------------------------------------------------------------

def test_the_served_files_become_the_two_delivered_tables():
    """The positive control for every refusal below: these files are accepted."""
    files = _files()
    ht.assert_one_build(FACTS, files)
    country, admin1 = _build(files)
    ht.check(country, admin1, DELIVERED, files)

    assert country.column_names == ["month_id", "admin1_gaul0_code", "lr_ged_sb", "lr_ged_ns",
                                    "lr_ged_os", "admin1_gaul0_name", "country_iso_a3"]
    assert admin1.column_names == ["month_id", "admin1_gaul1_code", "admin1_gaul0_code",
                                   "lr_ged_sb", "lr_ged_ns", "lr_ged_os", "admin1_gaul1_name",
                                   "admin1_gaul0_name", "country_iso_a3"]
    for table in (country, admin1):
        assert table.schema.field("month_id").type == pa.int64()
        for column in table.column_names:
            if column.endswith("_code") or column.startswith("lr_ged_"):
                assert table.schema.field(column).type == pa.float64(), column
        assert sorted(set(table["month_id"].to_pylist())) == list(DELIVERED)
    assert country.num_rows == len(DELIVERED) * len(COUNTRIES)
    assert admin1.num_rows == len(DELIVERED) * len(PROVINCES)


def test_values_are_copied_not_recomputed():
    country, admin1 = _build(_files())
    row = admin1.filter(pa.compute.and_(pa.compute.equal(admin1["month_id"], 122),
                                        pa.compute.equal(admin1["admin1_gaul1_code"], 201.0)))
    assert row["lr_ged_sb"].to_pylist() == [_deaths(122, 201)[0]]
    assert row["admin1_gaul1_name"].to_pylist() == ["P201"]
    assert row["admin1_gaul0_name"].to_pylist() == ["Beta"]
    # A country with events and no cell keeps its row and its name.
    gamma = country.filter(pa.compute.equal(country["admin1_gaul0_code"], 30.0))
    assert gamma.num_rows == len(DELIVERED)
    assert set(gamma["country_iso_a3"].to_pylist()) == {"CCC"}


# --- one build ------------------------------------------------------------------------------

def test_the_store_changing_build_while_read_is_refused():
    assert ht.same_build(FACTS, FACTS) == FACTS
    later = BuildFacts(**{**FACTS.__dict__, "source_digest": "e" * 16})
    with pytest.raises(ht.HistoryTablesError, match="changed build"):
        ht.same_build(FACTS, later)


@pytest.mark.parametrize("change", [
    {"index_patch": {("build_commit",): "f" * 40}},
    {"index_patch": {("files", rs.ADMIN1_TABLE, "sources", "ucdp", "last_valid_month_id"): 123}},
    {"index_patch": {("files", rs.COUNTRY_TABLE, "sources"): {}}},
    {"admin1_meta": {"source_digest": "0" * 16}},
], ids=["index-commit", "admin1-last-month", "country-no-ucdp-month", "admin1-file-digest"])
def test_a_reference_set_of_another_build_is_refused(change):
    with pytest.raises(ht.HistoryTablesError, match="not of the store's build"):
        ht.assert_one_build(FACTS, _files(**change))


def test_the_months_are_the_per_cell_files_and_end_at_the_cut():
    assert ht.delivered_months([123, 121, 124, 122, 121], FACTS) == DELIVERED
    with pytest.raises(ht.HistoryTablesError, match="gaps"):
        ht.delivered_months([121, 122, 124], FACTS)
    with pytest.raises(ht.HistoryTablesError, match="last complete month"):
        ht.delivered_months([121, 122, 123], FACTS)


# --- what the consumer refuses, refused here ------------------------------------------------

def test_a_missing_place_month_is_refused():
    rows = [r for r in _admin1_rows() if not (r[0] == 122 and r[1] == 102)]
    files = _files(admin1_rows=rows)
    country, admin1 = _build(files)
    with pytest.raises(ht.HistoryTablesError, match="province table has"):
        ht.check(country, admin1, DELIVERED, files)


def test_a_place_the_data_factory_lists_and_the_table_lacks_is_refused():
    rows = [r for r in _admin1_rows() if r[1] != 102]
    files = _files(admin1_rows=rows)
    country, admin1 = _build(files)
    with pytest.raises(ht.HistoryTablesError, match="3 places; the data factory lists 4"):
        ht.check(country, admin1, DELIVERED, files)


def test_provinces_that_do_not_add_up_to_their_country_are_refused():
    files = _files()
    rows = [(m, c, sb + (5.0 if (m, c) == (123, 20) else 0.0), ns, os_)
            for m, c, sb, ns, os_ in _country_rows(files)]
    files = _files(country_rows=rows)
    country, admin1 = _build(files)
    with pytest.raises(ht.HistoryTablesError, match="do not add up"):
        ht.check(country, admin1, DELIVERED, files)


def _country_rows(files):
    import pyarrow.csv as pacsv
    t = pacsv.read_csv(io.BytesIO(files[rs.COUNTRY_TABLE]))
    return list(zip(*(t[c].to_pylist() for c in
                      ("month_id", "country_id", "ged_sb_best", "ged_ns_best", "ged_os_best"))))


def test_a_province_under_two_countries_is_refused():
    rows = [(m, p, (20 if (p == 102 and m == 123) else c), *d) for m, p, c, *d in _admin1_rows()]
    files = _files(admin1_rows=rows)
    country, admin1 = _build(files)
    with pytest.raises(ht.HistoryTablesError, match="lies under two countries"):
        ht.check(country, admin1, DELIVERED, files)


def test_negative_deaths_are_refused():
    rows = [(m, p, c, (-1.0 if (m, p) == (121, 101) else sb), ns, os_)
            for m, p, c, sb, ns, os_ in _admin1_rows()]
    files = _files(admin1_rows=rows)
    country, admin1 = _build(files)
    with pytest.raises(ht.HistoryTablesError, match="negative"):
        ht.check(country, admin1, DELIVERED, files)


def test_a_code_without_a_name_row_is_refused():
    files = _files()
    files[rs.ADMIN1_NAMES] = b"gaul1_code,gaul1_name\n-1,\n101,P101\n102,P102\n301,P301\n"
    with pytest.raises(ht.HistoryTablesError, match="province codes have no name row"):
        ht.build_admin1_table(files, DELIVERED)


# --- the declaration ------------------------------------------------------------------------

def test_the_declaration_is_written_into_the_file_and_names_the_bytes(tmp_path):
    country, _ = _build(_files())
    entry = ht.declaration("country", FACTS, "land_gaul@00000000")
    sha = ht.write(country, tmp_path / ht.filename("country", "20261221_000000"), entry)
    path = tmp_path / "historical_country_20261221_000000.parquet"
    assert sha == hashlib.sha256(path.read_bytes()).hexdigest()
    read = json.loads(pq.read_metadata(path).metadata[ht.DECLARATION_KEY])
    assert read == entry
    assert type(read["last_valid_month_id"]) is int, (
        "views-faoapi compares the month with the per-cell file's as an int; 562.0 or '562' "
        "is refused"
    )
    per_cell = ht.declaration("pgm", FACTS, "land_gaul@00000000",
                              {"country": {"filename": path.name, "sha256": sha}})
    shared = ("stamp", "contract_version", "build_commit", "source_digest", "last_valid_month_id")
    assert {k: per_cell[k] for k in shared} == {k: read[k] for k in shared}
    assert per_cell["tables"]["country"] == {"filename": path.name, "sha256": sha}


def test_the_categories_are_never_the_per_cell_files():
    """views-faoapi takes the newest `historical` document as the per-cell file."""
    assert "historical" not in ht.CATEGORIES.values()
    assert ht.CATEGORIES == {"country": "historical_country", "admin1": "historical_admin1"}


# --- the manager's order --------------------------------------------------------------------

def _save_source():
    source = (Path(__file__).resolve().parent.parent / "views_postprocessing" / "unfao"
              / "managers" / "unfao.py").read_text()
    tree = ast.parse(source)
    return next(n for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "_save_contract")


def _line_of_call(node, name):
    lines = [c.lineno for c in ast.walk(node) if isinstance(c, ast.Call)
             and getattr(c.func, "attr", getattr(c.func, "id", None)) == name]
    assert lines, f"{name} is not called in _save_contract"
    return lines


def test_the_manager_builds_all_three_files_before_the_first_upload():
    """Every file, the forecast's included, is staged and checked before any upload (#396);
    the order of the uploads themselves is measured in test_delivery_order."""
    save = _save_source()
    first_upload = min(_line_of_call(save, "_upload_history") + _line_of_call(save, "upload_run"))
    assert max(_line_of_call(save, "_build_historical_artifact")) < first_upload
    assert max(_line_of_call(save, "stage_run")) < first_upload


def _store_arguments(source):
    """The argument of every reference_set call that names a store, as source text."""
    return [ast.unparse(c.args[0]) for c in ast.walk(ast.parse(source))
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
            and c.func.attr in {"store_build_facts", "fetch"}
            and ast.unparse(c.func.value) == "reference_set"]


def test_the_store_scan_sees_a_config_lookup():
    """Positive control: the scan below would see the defect it guards against."""
    assert _store_arguments('reference_set.fetch(self.configs.get("zarr_url"))') == [
        "self.configs.get('zarr_url')"]


def test_the_manager_names_the_store_its_queryset_declares():
    """The frame is fetched from the queryset's ``zarr_url``; ``self.configs`` never
    carries one, so reading it there refused every real delivery (#384, found staging)."""
    source = (Path(__file__).resolve().parent.parent / "views_postprocessing" / "unfao"
              / "managers" / "unfao.py").read_text()
    arguments = _store_arguments(source)
    assert len(arguments) == 3 and set(arguments) == {"self._zarr_url"}
    assert 'self._zarr_url = queryset.get("zarr_url")' in source


# --- staging and uploading ------------------------------------------------------------------

def _per_cell(months=DELIVERED):
    return pa.table({"month_id": pa.array([m for m in months for _ in range(2)], pa.int64()),
                     "priogrid_id": pa.array([1, 2] * len(months), pa.int64())})


def test_stage_writes_three_declared_files_that_name_each_other(tmp_path):
    staged = ht.stage(tmp_path, _per_cell(), facts=FACTS, files=_files(),
                      stamp="land_gaul@00000000", timestamp="20261221_000000")
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "historical_admin1_20261221_000000.parquet",
        "historical_country_20261221_000000.parquet",
        "historical_dataset_20261221_000000.parquet",
    ]
    per_cell = json.loads(pq.read_metadata(tmp_path / staged.historical).metadata[ht.DECLARATION_KEY])
    assert per_cell["kind"] == "pgm"
    for kind in ("country", "admin1"):
        named = per_cell["tables"][kind]
        data = (tmp_path / named["filename"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == named["sha256"]
        own = json.loads(pq.read_metadata(io.BytesIO(data)).metadata[ht.DECLARATION_KEY])
        assert own["kind"] == kind
        assert {k: own[k] for k in own if k != "kind"} == {
            k: per_cell[k] for k in per_cell if k not in ("kind", "tables")}
    assert pq.read_table(tmp_path / staged.historical).num_rows == _per_cell().num_rows


def test_stage_writes_nothing_when_a_table_is_refused(tmp_path):
    rows = [r for r in _admin1_rows() if r[1] != 102]
    with pytest.raises(ht.HistoryTablesError):
        ht.stage(tmp_path, _per_cell(), facts=FACTS, files=_files(admin1_rows=rows),
                 stamp="s", timestamp="t")
    assert list(tmp_path.iterdir()) == []


def test_stage_refuses_without_store_facts(tmp_path):
    with pytest.raises(ht.HistoryTablesError, match="no store build facts"):
        ht.stage(tmp_path, _per_cell(), facts=None, files=_files(), stamp="s", timestamp="t")


class _RecordingStore:
    def __init__(self):
        self.calls = []

    def upload(self, path, **kw):
        self.calls.append(kw)
        return f"id-{len(self.calls)}"


def test_upload_sends_the_tables_before_the_per_cell_file(tmp_path):
    staged = ht.stage(tmp_path, _per_cell(), facts=FACTS, files=_files(), stamp="s", timestamp="t")
    store = _RecordingStore()
    file_id, objects = ht.upload(store, staged, name="un_fao", targets=["lr_ged_sb"], description="d")
    assert [c["category"] for c in store.calls] == ["historical_country", "historical_admin1", "historical"]
    assert {c["name"] for c in store.calls} == {"un_fao"}
    assert {c["doc_type"] for c in store.calls} == {"model"}
    assert [c["filename"] for c in store.calls[:2]] == [
        staged.tables["country"]["filename"], staged.tables["admin1"]["filename"]]
    assert all(len(c["description"]) <= 255 for c in store.calls)
    assert file_id == "id-3"
    assert [o["file_id"] for o in objects] == ["id-1", "id-2", "id-3"]


def test_the_installed_store_accepts_both_categories():
    """pipeline-core's metadata class holds a closed list of categories, and below 3.7.0
    refuses these two at the upload, after the forecast is stored. The floor in
    pyproject.toml rules that out; this fails if a lock ever resolves below it."""
    datastore = pytest.importorskip("views_pipeline_core.modules.datastore.datastore")
    for category in ht.CATEGORIES.values():
        datastore.FileMetadata(loa="country", name="un_fao", type="model", targets=[],
                               description=None, category=category)
    with pytest.raises(ValueError):
        datastore.FileMetadata(loa="country", name="un_fao", type="model", targets=[],
                               description=None, category="not_a_category")
