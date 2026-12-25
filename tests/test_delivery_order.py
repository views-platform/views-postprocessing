"""The FAO delivery uploads its history before its forecast, and checks everything first (#396).

Why the order matters: the consumer serves the newest forecast manifest with the newest
per-cell history. In 1.6.0 the forecast went first, so a history upload refused after the
forecast manifest was stored left FAO served a new forecast with an old history; views-faoapi
measured that its live service stays green while doing so (views-datafactory#841,
2026-12-23). With the history first and the forecast manifest last, a refusal anywhere leaves
the consumer on the previous delivery.

The price of the new order is that the history now goes up before the forecast's own gates
would have run inside the old one-call sink. So the forecast is staged and gated first, and a
refused forecast must mean ZERO store calls. Both halves are measured here, on the manager's
real ``_save_contract`` with a store that records every call.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pytest

from views_postprocessing.contract.frames import build_prediction_frame
from views_postprocessing.contract.gaul_schema import CODE_COLS, COORD_COLS, METADATA_COLS
from views_postprocessing.contract.wire.sink import TornRunError
from views_postprocessing.delivery.draws import DrawsCollapseError

unfao = pytest.importorskip(
    "views_postprocessing.unfao.managers.unfao",
    reason="the manager needs views-pipeline-core",
)
from views_postprocessing.unfao import product  # noqa: E402

_GIDS = [100001, 100002, 100003, 100004, 100005, 100006]
_HISTORY = ["historical_country_t.parquet", "historical_admin1_t.parquet", "historical_dataset_t.parquet"]


class _Lease:
    def __init__(self, target, sample_count):
        values = np.tile(np.arange(sample_count, dtype=np.float32), (len(_GIDS), 1))
        frame = build_prediction_frame(values, np.full(len(_GIDS), 543, dtype=np.int64),
                                       np.array(_GIDS, dtype=np.int64))
        self.run_id = "fixture_run_0"
        self._value = (frame, [{"run_id": "fixture_run_0", "target": target, "time_id": 543,
                                "sample_count": sample_count,
                                "provenance": {"ensemble": "fixture_ensemble"}}])

    def load(self):
        return self._value


def _lookup() -> pa.Table:
    """A lookup covering exactly `_GIDS`, from the declared schema (as in test_torn_run)."""
    columns = {"priogrid_gid": pa.array(_GIDS, pa.int64())}
    for col in METADATA_COLS:
        if col in COORD_COLS:
            columns[col] = pa.array([10.25 + i for i in range(len(_GIDS))], pa.float64())
        elif col in CODE_COLS:
            columns[col] = pa.array(list(range(1, len(_GIDS) + 1)), pa.int64())
        else:
            columns[col] = pa.array([f"{col}-{i}" for i in range(len(_GIDS))])
    return pa.table(columns)


class _RecordingStore:
    """Records every upload; ``refuse_at`` (1-based) refuses that call, as Appwrite did on 19 Dec."""

    def __init__(self, refuse_at=None):
        self.calls, self.refused, self.refuse_at = [], [], refuse_at

    def upload(self, path, **kw):
        assert path.exists(), f"{path.name} was uploaded before it was staged"
        if self.refuse_at == len(self.calls) + 1:
            self.refused.append(kw)
            raise RuntimeError("limit_file_size_exceeded (simulated)")
        self.calls.append(kw)
        return f"id-{len(self.calls)}"


def _run_save(tmp_path, monkeypatch, *, sample_count, upload_enabled=True, refuse_at=None):
    store = _RecordingStore(refuse_at)
    built, verified = [], []
    monkeypatch.setattr(unfao, "_build_partner_store", lambda model_path: built.append(1))
    monkeypatch.setattr(unfao, "_ContractStorePort", lambda datastore: store)
    monkeypatch.setattr(unfao, "_assert_delivery_is_findable",
                        lambda *a: verified.append(a))
    monkeypatch.setattr(unfao.gaul_lookup, "load", _lookup)

    def build_history(directory, lookup):
        for name in _HISTORY:
            (directory / name).write_bytes(b"staged")
        staged = SimpleNamespace(
            directory=directory, historical=_HISTORY[2],
            tables={"country": {"filename": _HISTORY[0]}, "admin1": {"filename": _HISTORY[1]}},
            table_description=lambda kind: f"{kind} table",
        )
        return staged, "per-cell description"

    manager = SimpleNamespace(
        _forecast_resolution={t: _Lease(t, sample_count) for t in ("lr_ged_sb", "lr_ged_ns")},
        _historical_frame=object(),
        _model_path=SimpleNamespace(data_generated=tmp_path),
        configs={"wire_upload_enabled": upload_enabled, "targets": ["lr_ged_sb", "lr_ged_ns"]},
        _build_historical_artifact=build_history,
    )
    error = None
    try:
        summary = unfao.UNFAOPostProcessorManager._save_contract(manager)
    except Exception as exc:  # the refusal test inspects it
        summary, error = None, exc
    return SimpleNamespace(store=store, built=built, verified=verified, summary=summary, error=error)


def test_the_history_goes_up_first_and_the_forecast_manifest_last(tmp_path, monkeypatch):
    run = _run_save(tmp_path, monkeypatch, sample_count=product.S_MIN)
    assert run.error is None, run.error
    categories = [c["category"] for c in run.store.calls]
    assert categories[:3] == ["historical_country", "historical_admin1", "historical"]
    assert set(categories[3:]) == {"forecast"}, "nothing of the history may follow the forecast"
    assert run.store.calls[-1]["doc_type"] == "sampled_forecast_manifest"
    assert [c["doc_type"] for c in run.store.calls[3:-1]].count("sampled_forecast_sidecar") == 1
    run_level = [c for c in run.store.calls if c["doc_type"] != "sampled_forecast_shard"][3:]
    assert [c["targets"] for c in run_level] == [["lr_ged_sb", "lr_ged_ns"]] * 2, "sidecar, manifest"
    assert run.summary["uploaded"] is True


def test_the_read_back_covers_every_uploaded_object(tmp_path, monkeypatch):
    run = _run_save(tmp_path, monkeypatch, sample_count=product.S_MIN)
    (_, consumer, legs, objects), = run.verified
    assert consumer == product.CONSUMER_DOCUMENT_NAME
    assert legs == {"forecast": run.summary["manifest_file_id"], "historical": "id-3"}
    assert [o["file_id"] for o in objects] == [f"id-{i}" for i in range(1, len(run.store.calls) + 1)]


def test_a_refused_forecast_uploads_nothing_not_even_the_history(tmp_path, monkeypatch):
    """The new order's one risk: the history must not go up when the forecast would refuse."""
    run = _run_save(tmp_path, monkeypatch, sample_count=product.S_MIN - 1)
    assert isinstance(run.error, DrawsCollapseError), f"refused by the §6 gate, not {run.error!r}"
    assert run.store.calls == [], (
        f"{len(run.store.calls)} upload(s) before the forecast's own gate refused the run"
    )


def test_the_interlock_builds_no_store_and_calls_nothing(tmp_path, monkeypatch):
    run = _run_save(tmp_path, monkeypatch, sample_count=product.S_MIN, upload_enabled=False)
    assert run.error is None, run.error
    assert run.built == [] and run.store.calls == [] and run.verified == []
    assert run.summary["uploaded"] is False


def test_a_forecast_refused_after_the_history_names_the_history_as_landed(tmp_path, monkeypatch, caplog):
    """The store is not clean when the forecast's first upload fails: the history is in it."""
    with caplog.at_level("ERROR"):
        run = _run_save(tmp_path, monkeypatch, sample_count=product.S_MIN, refuse_at=4)
    assert isinstance(run.error, TornRunError), run.error
    assert run.store.refused[0]["category"] == "forecast"
    message = str(run.error)
    assert "Nothing is confirmed" not in message
    assert "3 of 7 objects" in message, "3 history files landed, of 3 + 2 shards + sidecar + manifest"
    for i, name in enumerate(_HISTORY, start=1):
        assert f"{name}#id-{i}" in message
        assert f"name={name} file_id=id-{i}" in caplog.text, "the ERROR ledger must carry the history"
    assert run.verified == []


def test_a_history_refused_part_way_is_a_torn_run_and_the_forecast_is_not_tried(tmp_path, monkeypatch):
    run = _run_save(tmp_path, monkeypatch, sample_count=product.S_MIN, refuse_at=3)
    assert isinstance(run.error, TornRunError), run.error
    assert run.store.refused[0]["category"] == "historical"
    assert [c["category"] for c in run.store.calls] == ["historical_country", "historical_admin1"]
    message = str(run.error)
    assert f"{_HISTORY[0]}#id-1" in message and f"{_HISTORY[1]}#id-2" in message
    assert repr(_HISTORY[2]) in message
