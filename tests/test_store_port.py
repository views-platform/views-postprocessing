"""The store port's refusals, tested — register C-79 (``upload``) and C-99 (``download``).

**This code had zero tests until 2026-08-05**, while the comment beside it called it
"the whole mechanism". It is: pipeline-core's store, on a metadata failure *after* the
file is uploaded, logs the error and **returns** ``success=False`` rather than raising.
A caller that discards the result therefore ships a file with no metadata document —
invisible to the consumer, which is what happened to run-0's historical artifact on
2026-07-27. This port is the thing that turns that into a refusal.

``download`` is the same fault in the method next door, and it went untested here for
another nine days: it chained ``.get()`` onto an unvalidated result, so a store result
whose ``data`` was null raised ``AttributeError`` three frames away instead of naming
the file that failed. views-crafdapi lost an evening to it on 2026-08-13. C-79's own
resolution note — *an unrecognised result should be refused and named, not adapted to
silently* — was already the specification; it had simply never been applied twice.

Testable now for a reason worth stating: the standing excuse for source-scanning
manager-side facts is that the managers need Appwrite env and a views-models path
manager to instantiate. ``_ContractStorePort`` needs neither — it takes a store object
and calls four methods on it. A fake store is enough, so the excuse never applied here.
"""

from __future__ import annotations

from dataclasses import dataclass

import ast
import re
import pytest

from pathlib import Path

from tests.conftest import PARTNER_PACKAGES
from views_postprocessing.contract import store_metadata

_PKG = Path(__file__).resolve().parent.parent / "views_postprocessing"


@dataclass
class _Result:
    """Shaped like pipeline-core's ``OperationResult``: a ``success`` bool plus error.

    The field ORDER matches the real dataclass — ``success, data, error, code``
    (``modules/appwrite/file.py:282``, read in the installed 3.3.5) — although every
    construction in this file is by keyword. A double whose order differs would let a
    future positional ``_Result(True, {"file_id": x})`` set ``error`` and leave ``data``
    empty, and the characterization that asserts ``upload`` returns ``None`` would then
    pass for entirely the wrong reason.

    ``data`` is declared as ``object`` rather than ``dict`` for the reason ``_Downloaded``
    gives below: the characterization tests for ``upload``'s RETURN value (#360) turn on
    what happens when it is not a dict.
    """

    success: object
    data: object = None
    error: str | None = None
    code: str | None = None


class _SuccessWithoutData:
    """A successful result carrying no ``data`` attribute at all.

    Not a dataclass, because the point is the ABSENCE of the attribute — a dataclass
    with a default would still have it. ``upload`` reads ``data`` with ``getattr(...,
    None)``, so this is the shape that distinguishes "no attribute" from "attribute
    holding None", and both must yield ``None`` rather than raising.
    """

    success = True
    error = None


class _MetadataSearchIncomplete(RuntimeError):
    """Stands in for pipeline-core's ``MetadataSearchIncomplete`` (``datastore.py:74``).

    Declared here rather than imported for the reason the module docstring gives about
    this whole file: the port needs no Appwrite environment and no pipeline-core import
    to be tested, and borrowing a class from the library would put one back. The real
    one is also a ``RuntimeError`` subclass, which is the only property asserted.
    """


@dataclass
class _MetadataResult:
    """Shaped like ``get_file_metadata``'s result: ``.to_dict()["data"]`` is the document.

    Deliberately a separate double from ``_Downloaded`` even though the envelope is the
    same shape. They answer to different methods and will drift apart the moment either
    store method changes independently; two six-line doubles are cheaper here than one
    whose name fits neither caller.
    """

    doc: object

    def to_dict(self):
        return {"data": self.doc}


@dataclass
class _Downloaded:
    """Shaped like the store's download result: ``.to_dict()["data"]["file_bytes"]``.

    ``data`` is declared as ``object`` rather than ``dict`` on purpose — the whole of
    C-99 is what happens when it is not a dict.
    """

    data: object

    def to_dict(self):
        return {"data": self.data}


class _FakeStore:
    """Records the upload and returns whatever results the test declares."""

    def __init__(
        self,
        result,
        downloaded=None,
        latest_id="id-a",
        metadata_record=None,
        documents_error=None,
    ):
        self.result = result
        self.downloaded = downloaded
        self.latest_id = latest_id
        self.metadata_record = metadata_record
        self.documents_error = documents_error
        self.calls = []
        self.downloads = []
        self.metadata_queries = []
        self.latest_queries = []
        self.metadata_file_ids = []
        self.documents_result = [{"filename": "a.parquet", "fileId": "id-a"}]

    def upload_data(self, **kwargs):
        self.calls.append(kwargs)
        return self.result

    def download_prediction(self, file_id):
        self.downloads.append(file_id)
        return self.downloaded

    def get_predictions_by_metadata(self, filters=None):
        if self.documents_error is not None:
            raise self.documents_error
        self.metadata_queries.append(dict(filters) if filters else filters)
        return self.documents_result

    def get_latest_file_id(self, *, filters):
        """Keyword-only on purpose — the port calls it ``filters=filters`` (#360).

        The real method takes ``filters`` positionally-or-by-keyword, so this double is
        STRICTER than the thing it stands in for. That is the point: it pins the calling
        convention, so #362's factory cannot quietly swap in something that only accepts
        a positional argument. A real store still satisfies this call; the test would
        fail only if the PORT stopped using the keyword.
        """
        # A COPY is recorded, not the caller's object. The real
        # `get_predictions_by_metadata` mutates the dict it is given —
        # `filters["name"] = self.model_path.model_name` (`datastore.py:427`) — so a
        # double that stored the reference would compare the caller's dict with itself
        # and could not see an in-place edit at all. Today every call site passes a
        # fresh dict (`contract/wire/source_selection.py`), which is what makes that
        # mutation harmless rather than a defect.
        self.latest_queries.append(dict(filters) if filters else filters)
        return self.latest_id

    def get_file_metadata(self, file_id):
        self.metadata_file_ids.append(file_id)
        return self.metadata_record


def _port(partner: str, result, downloaded=None, **store_fields):
    """The partner's port, wrapping a fake store. Needs no Appwrite environment."""
    module = __import__(
        f"views_postprocessing.{partner}.store_port", fromlist=["_ContractStorePort"]
    )
    store = _FakeStore(result, downloaded, **store_fields)
    return module._ContractStorePort(store), store


def _upload(port, tmp_path):
    """Drive one upload and RETURN what the port returned.

    It discarded the return value until #360, which is why nothing asserted the file id
    the port hands back — see the characterization tests at the end of this file.
    """
    payload = tmp_path / "artifact.parquet"
    payload.write_bytes(b"x")
    return port.upload(
        payload,
        filename=payload.name,
        name="un_fao",
        doc_type="model",
        category="historical",
        loa="pgm",
        targets=["lr_ged_sb"],
        description="{}",
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_successful_upload_is_accepted(partner, tmp_path):
    """The happy path must not raise, or the guard would block every delivery."""
    port, store = _port(partner, _Result(success=True))
    _upload(port, tmp_path)
    assert len(store.calls) == 1, "the port must forward exactly one upload to the store"


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_reported_failure_is_refused_and_names_the_error(partner, tmp_path):
    """The defect this port exists for: uploaded file, failed metadata, success=False."""
    port, _ = _port(partner, _Result(success=False, error="metadata storage failed"))
    with pytest.raises(RuntimeError) as excinfo:
        _upload(port, tmp_path)
    message = str(excinfo.value)
    assert "metadata storage failed" in message, (
        "the refusal must carry the store's own error — an operator debugging a partial "
        "upload should not have to go find it"
    )
    assert "orphan" in message, (
        "the refusal must say what the failure MEANS: a file with no metadata document, "
        "which is invisible to the consumer rather than absent"
    )


@pytest.mark.parametrize(
    "result, why",
    [
        (None, "the store returned nothing at all"),
        (_Result(success=None), "success is None — the fail-open case C-79 named"),
        (_Result(success="ok"), "success is a truthy non-bool"),
        (object(), "the result has no success attribute"),
    ],
)
@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_an_unrecognised_result_is_refused_rather_than_assumed_good(
    partner, result, why, tmp_path
):
    """Fail CLOSED. This is the polarity fix, and it is the whole of C-79.

    The check was ``if success is False``, so every case above sailed through as though
    the upload had worked. Today ``upload_data`` has one return path and ``success`` is
    a ``bool``, so the two polarities agree — but "today" is doing a lot of work in that
    sentence, and this entry's own trigger is *when pipeline-core changes what
    ``upload_data`` returns*. Fail-open is the wrong side to be on when the question is
    whether a partner delivery actually landed.
    """
    port, _ = _port(partner, result)
    with pytest.raises(RuntimeError, match="did not fully succeed"):
        _upload(port, tmp_path)


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_refusal_names_what_it_actually_got(partner, tmp_path):
    """A refusal an operator cannot act on is barely better than no refusal.

    ``success=None`` and ``success=False`` are different faults — one is a store that
    reported a failure, the other a store whose contract moved. The message has to
    separate them or the next person re-runs the delivery instead of reading a changelog.
    """
    port, _ = _port(partner, _Result(success=None))
    with pytest.raises(RuntimeError) as excinfo:
        _upload(port, tmp_path)
    assert "success=None" in str(excinfo.value)


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_port_forwards_every_declared_field(partner, tmp_path):
    """The port is a four-method seam; dropping a field here loses it silently.

    ``name`` in particular is what the consumer filters on (register C-77) — an upload
    that arrives without it is stored, billed, and unretrievable.
    """
    port, store = _port(partner, _Result(success=True))
    _upload(port, tmp_path)
    forwarded = store.calls[0]
    # Note `doc_type` -> `type`: the port renames it on the way through, because
    # `type` is the store's field name and a builtin here. That rename is the kind of
    # thing a seam quietly loses, which is why the field list is asserted rather than
    # assumed.
    for field in ("file", "filename", "name", "type", "category", "loa", "targets",
                  "description"):
        assert field in forwarded, f"the port dropped {field!r} on its way to the store"
    assert forwarded["name"] == "un_fao"
    assert forwarded["category"] == "historical"
    assert forwarded["type"] == "model", "doc_type must arrive as the store's `type`"


# ---------------------------------------------------------------------------
# `download` — the same polarity, on the method C-79 missed (register C-99).
# ---------------------------------------------------------------------------

_FILE_ID = "68b0f2c19a4e7d3c5a11"


def _download(port):
    return port.download(_FILE_ID)


@pytest.mark.parametrize("payload", [b"shard-bytes", bytearray(b"shard-bytes")])
@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_downloaded_artifact_is_returned_as_bytes(partner, payload):
    """The happy path, and the one conversion the port is allowed to make.

    ``bytearray`` is accepted and normalised because it is bytes by any useful
    definition; everything else is refused below. If this test did not exist the
    refusal could be tightened until nothing passed and the suite would not notice.
    """
    port, store = _port(partner, _Result(success=True), _Downloaded({"file_bytes": payload}))
    assert _download(port) == b"shard-bytes"
    assert store.downloads == [_FILE_ID], "the port must forward the pinned id unchanged"


@pytest.mark.parametrize(
    "downloaded, why",
    [
        (_Downloaded(None), "data is present and null — the crash of 2026-08-13"),
        (_Downloaded({}), "data carries no file_bytes at all"),
        (_Downloaded({"file_bytes": None}), "file_bytes is present and null"),
        (_Downloaded({"file_bytes": ""}), "file_bytes is a str, not bytes"),
        (_Downloaded({"file_bytes": b""}), "file_bytes is bytes but empty"),
        (_Downloaded("not-a-dict"), "data is not a mapping"),
        (None, "the store returned nothing at all"),
        (object(), "the result has no to_dict()"),
    ],
)
@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_download_that_is_not_bytes_is_refused_rather_than_returned_as_none(
    partner, downloaded, why
):
    """Fail CLOSED. This is C-79's polarity applied to the method next door.

    The original ``.get("data", {}).get("file_bytes", None)`` handled exactly one of
    these — a *missing* ``data`` key. Every other row here either returned ``None`` to a
    caller that could not tell it from an empty artifact, or raised ``AttributeError``
    from inside a dict comprehension three frames away.

    ``b""`` is refused with the rest deliberately: no shard, sidecar or manifest is ever
    zero-length, so an empty payload is a failed download wearing a valid type, and
    returning it only moves the same crash to the parser.
    """
    port, _ = _port(partner, _Result(success=True), downloaded)
    with pytest.raises(RuntimeError, match="did not return usable bytes"):
        _download(port)


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_download_refusal_names_the_file_id_and_what_it_got(partner):
    """The defect was never that it failed — it was that the failure said nothing.

    The crash an operator actually saw was ``'NoneType' object has no attribute 'get'``,
    raised inside a dict comprehension over pinned ids. It named no file, did not say a
    download had failed, and sent views-crafdapi looking for an OOM kill that turned out
    to be a different process. The id is in hand at this point; a refusal that drops it
    is barely better than the crash.
    """
    port, _ = _port(partner, _Result(success=True), _Downloaded(None))
    with pytest.raises(RuntimeError) as excinfo:
        _download(port)
    message = str(excinfo.value)
    assert _FILE_ID in message, "the refusal must name the file_id it was given"
    assert "download" in message, "the refusal must say that a DOWNLOAD failed"
    assert "NoneType" in message, (
        "the refusal must name what it actually got, or the reader cannot tell a store "
        "that returned nothing from one whose result shape moved"
    )


def test_the_two_partners_ports_have_not_drifted():
    """The duplication C-33 blesses is only safe while the copies stay equal.

    Both partners carry this file byte for byte, which is the standing per-partner-track
    decision (C-33), not an accident. What makes that decision cheap is that a reader can
    treat one file as the truth; what makes it dangerous is a fix applied to one copy and
    not the other, which nothing in this repository would have noticed until now.

    **Be precise about what this does not catch.** It would *not* have caught C-99. That
    drift was between two METHODS of the same class — ``upload`` was fixed in both
    partners on 2026-08-05 and ``download`` in neither — so both files stayed perfectly
    identical while carrying the defect for nine days. This guard closes the other axis,
    the partner-vs-partner one, which is real but was never the thing that bit.
    """
    sources = {
        partner: (_PKG / partner / "store_port.py").read_text()
        for partner in PARTNER_PACKAGES
    }
    first, *rest = sorted(sources)
    for other in rest:
        assert sources[first] == sources[other], (
            f"{first}/store_port.py and {other}/store_port.py have diverged. The port is "
            "duplicated per partner on purpose (C-33), and the copies carry no "
            "partner-specific content at all — so a difference here is a fix that landed "
            "in one partner and not the other, which is how the same delivery bug ships "
            "twice. Apply it to both, or if the divergence is deliberate, say so in "
            "C-33 and replace this check with one that allows it."
        )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_documents_forwards_the_filters_to_the_store_unchanged(partner):
    """#312 review, finding 3: `documents()` had no test anywhere.

    It is the fifth method on the port and the only one the per-object findability
    check depends on. The findability tests inject plain callables, so a rename or
    signature change in pipeline-core's `get_predictions_by_metadata` would have
    surfaced during a live delivery — after the upload had already happened. Absorbing
    exactly that change is the port's job, so the port is where it must be asserted.
    """
    port, store = _port(partner, None)
    filters = {"name": "un_fao", "category": "forecast", "type": "sampled_forecast_shard"}
    got = port.documents(filters)

    assert store.metadata_queries == [filters], (
        "documents() must forward the filters verbatim — the guard's whole premise is "
        "that it asks the store the same question views-faoapi asks"
    )
    assert got == store.documents_result


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_documented_datastore_contract_lists_every_method_the_port_calls(partner):
    """A double satisfying the docstring must actually work.

    `/code-review` caught that the module header said "four-method port" when
    `documents` made it five. Fixing the header missed the thing that matters: the
    class docstring also enumerates the datastore methods a caller must supply, and
    `get_predictions_by_metadata` was absent from it. A test double built to the
    documented contract raised AttributeError — mid-delivery, after the upload.

    Derived from the source rather than listed here, so the assertion cannot rot the
    way the prose did (ADR-014 §2: prove the guard's inputs are real).
    """
    source = (_PKG / partner / "store_port.py").read_text()
    called = set(re.findall(r"self\._dsm\.(\w+)\(", source))
    assert called, "found no datastore calls — this guard is scanning the wrong thing"

    tree = ast.parse(source)
    doc = "\n".join(
        [ast.get_docstring(tree) or ""]
        + [
            ast.get_docstring(n) or ""
            for n in ast.walk(tree)
            if isinstance(n, ast.ClassDef)
        ]
    )
    documented = set(re.findall(r"``(\w+)``", doc))
    missing = sorted(called - documented)
    assert not missing, (
        f"{partner}/store_port.py calls {missing} on the datastore but its class "
        "docstring does not list them. A caller building to the documented contract "
        "gets an AttributeError during a delivery, after the upload has happened."
    )


# ---------------------------------------------------------------------------
# Characterization: what the store returns (story #360, epic #359).
#
# These record what the port does TODAY, in Michael Feathers' sense
# (*Working Effectively with Legacy Code*, ch. 13): no assertion below says what the
# behaviour ought to be, and a failure here means the behaviour moved, not that it is
# wrong. They exist because the delivery write is to be moved behind a gateway, and
# nothing can be substituted for a contract nobody wrote down.
#
# The one fact the whole epic turns on is already named at the top of this file:
# **failure arrives as a return value, not an exception** — for `upload_data`.
# pipeline-core states it in its own module header: "upload_data() reports failure by
# RETURN VALUE, not by exception. The SDK's AppwriteException is converted to
# OperationResult(success=False) inside the storage module, so an `except` around this
# call will not fire."
#
# **That is true of `upload_data` and NOT true of all five methods, which is the trap.**
# `get_predictions_by_metadata` RAISES `MetadataSearchIncomplete` (a `RuntimeError`
# subclass, `datastore.py:74`) when the search itself fails, by a deliberate decision
# recorded in pipeline-core's own comment at `datastore.py:442`: returning `[]` would
# state something about the shelf rather than about the lookup, and the FAO delivery
# would then report nothing to deliver — "a false negative to an external counterparty,
# produced by a failure we had already detected".
#
# So a reader who takes "failure is a return value" as the rule for the whole seam will
# write a gateway with no exception handling on the search. This repository's register
# records that exact mistake as C-104's most expensive form: a review once concluded the
# handling was dead code by missing this. It is characterized below rather than left to
# the header.
#
# Signatures below were read in the pipeline-core INSTALLED in
# `views-models/envs/views-postprocessing` on 2026-11-28, which is **3.3.5** — below
# this repository's own declared floor of 3.6.0, because the launcher pin has not been
# bumped yet (views-models#757). So they are the versions production runs today, not
# the versions this repository declares. What is asserted here is this port's own
# behaviour against a double, which does not depend on that difference; the version is
# recorded because the next reader will otherwise re-derive it.
# ---------------------------------------------------------------------------

_UPLOADED_ID = "68c1a4b2e7f09d3a1b22"


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_successful_upload_returns_the_file_id_from_data(partner, tmp_path):
    """The return value is the only way the caller learns WHICH file it just wrote.

    It feeds the read-back that proves the delivery landed (register C-94), and that
    check is scoped to this run by this id. Nothing asserted it before #360: the test
    helper above discarded the return, so `upload` could have returned `None` on the
    happy path and all 43 tests in this file would still have passed.
    """
    port, _ = _port(partner, _Result(success=True, data={"file_id": _UPLOADED_ID}))
    assert _upload(port, tmp_path) == _UPLOADED_ID


@pytest.mark.parametrize(
    "result, observed",
    [
        (
            _SuccessWithoutData(),
            "the result carries no `data` attribute at all",
        ),
        (
            _Result(success=True, data=None),
            "`data` is present and null",
        ),
        (
            _Result(success=True, data={}),
            "`data` is a dict carrying no `file_id`",
        ),
        (
            _Result(success=True, data={"fileId": _UPLOADED_ID}),
            "`data` carries Appwrite's own spelling, `fileId`, not `file_id`",
        ),
        (
            _Result(success=True, data=[{"file_id": _UPLOADED_ID}]),
            "`data` is a list, not a mapping",
        ),
        (
            _Result(success=True, data="no-id-here"),
            "`data` is a string",
        ),
    ],
)
@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_an_upload_whose_data_carries_no_file_id_returns_none_and_does_not_raise(
    partner, result, observed, tmp_path
):
    """Recorded, not endorsed: a successful upload with no usable id returns ``None``.

    This is the asymmetry a substitute has to reproduce. ``upload`` fails CLOSED on
    ``success`` — anything but ``True`` raises — and fails OPEN on the id, returning
    ``None`` to a caller that asked which file was written and cannot tell "no id in the
    result" from "no upload happened".

    The fourth row deserves a note, because it looks like a defect and is not.
    **Both spellings are live in this seam, and each is correct where it appears.**
    ``upload_data`` builds ``data={"file_id": uploaded_file_id, ...}`` on both its
    success and its partial-success paths (``modules/appwrite/file.py:2244, 2252`` in
    the installed 3.3.5), so ``file_id`` is the right key to read here. ``fileId`` is
    Appwrite's own spelling and appears in the metadata *documents* that
    ``get_predictions_by_metadata`` and ``get_file_metadata`` return — which is why
    ``get_latest_file_id`` reads ``latest_file.get("fileId")`` from one of those
    documents, and the two are not in conflict.

    The row stays because the distinction is worth pinning: a gateway that normalised
    one spelling to the other across the whole seam would break whichever call it
    normalised against.
    """
    port, _ = _port(partner, result)
    assert _upload(port, tmp_path) is None, observed


# ---------------------------------------------------------------------------
# `latest_file_id` — a plain optional string, NOT a result object.
# ---------------------------------------------------------------------------

_FILTERS = {"name": "un_fao", "category": "forecast", "loa": "pgm"}


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_latest_file_id_forwards_the_filters_by_keyword_and_returns_the_id(partner):
    """Two facts in one: the id comes back bare, and ``filters`` travels by keyword.

    Bare is the fact that matters for a substitute. ``get_latest_file_id`` is typed
    ``Optional[str]`` and returns ``files_list[0].get("fileId")`` — no ``success``, no
    ``.data``, no envelope.

    The five adapted methods are **not uniform**, and the split is three to two.
    ``upload_data``, ``download_prediction`` and ``get_file_metadata`` each return an
    ``OperationResult``; ``get_latest_file_id`` returns a bare string or ``None``; and
    ``get_predictions_by_metadata`` returns a bare list — and is also the one that
    **raises** rather than reporting failure in its return value (characterized below).
    So a gateway that wrapped every answer in one envelope would break the last two, a
    gateway that unwrapped everything would break the first three, and a gateway that
    assumed none of them raise would break the search. This is where that is written
    down.
    """
    port, store = _port(partner, None, latest_id=_UPLOADED_ID)
    # A COPY is handed over, so `_FILTERS` stays the independent expectation. Passing
    # the module-level dict itself made this assertion unfalsifiable: the port could
    # edit the dict in place and the recorded value would still equal `_FILTERS`,
    # because `_FILTERS` would have been edited too. Verified by mutation — a port that
    # sets `filters["name"]` left all 77 tests green until this line changed.
    got = port.latest_file_id(dict(_FILTERS))

    assert got == _UPLOADED_ID, "the id must come back unwrapped"
    assert store.latest_queries == [_FILTERS], (
        "the filters must reach the store unchanged — neither re-keyed nor edited in "
        "place. The real `get_predictions_by_metadata` does edit the dict it is given "
        "(`filters[\"name\"] = self.model_path.model_name`), so a port that also did "
        "would leave two writers on one object and no way to tell which won."
    )


@pytest.mark.parametrize("no_match", [None, ""])
@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_latest_file_id_passes_a_no_match_straight_through_without_refusing(
    partner, no_match
):
    """No match is a legitimate answer here, and the port adds no judgement of its own.

    ``get_latest_file_id`` returns ``None`` when nothing matches the filters, and can
    also return a falsy value when a document matched but carried no ``fileId`` — its
    own code logs "Latest file found but missing 'fileId' field" and returns it anyway.
    The port forwards both untouched.

    That is deliberate and it is asserted here so a substitute does not "improve" on it:
    the refusal lives one layer up, in ``delivery/findability``, whose comment on the
    resolution step records that **any falsy value is refused** there. (Cited by file and
    wording rather than by line, for the reason ``store_port.upload`` gives about its own
    citation: *the file is the claim; its line number moves between releases*.) Moving
    the refusal down into the port would make the two layers disagree about what an empty
    answer means.
    """
    port, _ = _port(partner, None, latest_id=no_match)
    assert port.latest_file_id(dict(_FILTERS)) == no_match


# ---------------------------------------------------------------------------
# `documents` — a plain list.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_documents_returns_an_empty_list_unchanged_rather_than_none_or_a_refusal(
    partner,
):
    """An empty result is data, not an error, and the port keeps it that way.

    ``get_predictions_by_metadata`` is typed ``List[Dict[str, Any]]`` and returns ``[]``
    when nothing matches, and the port passes that straight through.

    An earlier version of this docstring justified the test by saying the findability
    check reads the LENGTH of what comes back and would raise ``TypeError`` on ``None``.
    Both halves were wrong, and the correction is worth keeping rather than quietly
    deleting: ``delivery/findability`` iterates with ``for doc in list_documents(filters)
    or ()``, so it never takes a length and already tolerates ``None``. The real reason
    to pin the empty list is narrower and still worth pinning — an empty result is
    *data* here, meaning "asked, and nothing matched", and it has to stay distinguishable
    from the failure characterized below, which means "could not ask". Those two must
    not arrive looking the same, and that distinction is the one C-99 and C-103 are about.
    """
    port, store = _port(partner, None)
    store.documents_result = []
    assert port.documents(dict(_FILTERS)) == []


# ---------------------------------------------------------------------------
# `file_metadata` — recorded although nothing in this repository calls it.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_file_metadata_unwraps_the_store_document_to_exactly_the_declared_keys(partner):
    """**No code on the delivery path calls this method** (checked 2026-11-28).

    A grep for calls of ``file_metadata`` over the package finds the two port
    definitions, the adapter they delegate to, and — since this story — these tests. No
    manager, wire port or delivery check calls it. It is recorded anyway, for two
    reasons. It is one of the five methods the class docstring tells a substitute it must
    supply, so a gateway built to that contract will implement it. And it is the only one
    of the five that transforms rather than forwards: it collapses the store's document
    into exactly ``FILE_META_KEYS``, dropping every other field the document carries.

    Whether the port should keep an uncalled method is a separate question, parked in the
    epic's tracking issue (#363) rather than decided here.
    """
    document = {
        "name": "un_fao",
        "loa": "pgm",
        "category": "forecast",
        "targets": ["lr_ged_sb"],
        "$id": "dropped-by-design",
        "$createdAt": "2026-11-28T00:00:00.000+00:00",
    }
    port, store = _port(partner, None, metadata_record=_MetadataResult(document))
    got = port.file_metadata(_UPLOADED_ID)

    assert store.metadata_file_ids == [_UPLOADED_ID], "the file id must be forwarded"
    assert set(got) == set(store_metadata.FILE_META_KEYS), (
        "the port returns exactly the declared identity keys — the store's own `$id` and "
        "`$createdAt` are dropped here, which is the one transformation in this seam"
    )
    assert got["targets"] == ["lr_ged_sb"]


@pytest.mark.parametrize(
    "document, expected, why",
    [
        ({}, {"name": None, "loa": None, "category": None, "targets": None}, "the document is empty"),
        (None, {"name": None, "loa": None, "category": None, "targets": None}, "`data` is present and null"),
        (
            {"name": "un_fao"},
            {"name": "un_fao", "loa": None, "category": None, "targets": None},
            "the document carries only some of the declared keys, and the one it does "
            "carry survives while the rest read as None",
        ),
    ],
)
@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_file_metadata_reports_an_absent_field_as_none_rather_than_raising(
    partner, document, expected, why
):
    """Absence reads as ``None`` here, which is the opposite polarity to ``download``.

    Both methods unwrap ``.to_dict()["data"]`` from the same store. ``download`` refuses
    anything it cannot use, because a missing payload means the delivery cannot proceed.
    ``file_metadata`` returns ``None`` per key, because the adapter it delegates to says
    so in as many words: *absence is a fact about the document the caller may want to act
    on, not a malformed input*.

    The two are recorded side by side deliberately. A gateway author reading only one of
    them would be likely to make the other consistent with it, and that would either
    turn a legitimate empty field into a refusal or turn a failed download into a silent
    ``None``.

    The expected dict is written out in full on each row, which is not merely style.
    The first version of this test asserted ``got == {key: expected.get(key) for key in
    got}`` — it built the expectation out of the actual result, so it would have passed
    on an empty dict and on a port that dropped absent keys instead of reporting them as
    ``None``. Verified by mutation: making the adapter drop absent keys left all eight of
    these green. A guard whose expectation is derived from the observation cannot fail,
    which is what this repository's register calls Cluster O.
    """
    port, _ = _port(partner, None, metadata_record=_MetadataResult(document))
    assert port.file_metadata(_UPLOADED_ID) == expected, why


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_failed_metadata_search_propagates_instead_of_arriving_as_an_empty_list(
    partner,
):
    """The exception to this epic's headline fact, and the one worth knowing.

    ``upload_data`` reports failure by return value. ``get_predictions_by_metadata``
    does **not**: when the search itself fails it raises ``MetadataSearchIncomplete``,
    and pipeline-core's comment beside that raise says why in its own words — returning
    ``[]`` would be "a statement about the shelf rather than about the lookup", and the
    FAO delivery would then "report nothing to deliver — a false negative to an external
    counterparty, produced by a failure we had already detected".

    The port does not catch it, and that is the behaviour recorded here: whatever the
    store raises reaches the caller unchanged. The handling lives one layer up, in
    ``delivery/findability``, which converts it into a refusal that says *could not ask*
    rather than *asked and got nothing* — the distinction C-99 and C-103 exist for, and
    the reason the empty-list case above is tested separately from this one.

    Without this test the characterization would have asserted the opposite of the truth
    for one of its five methods. Register C-104 records a review that reached exactly
    that conclusion and declared the handling dead code.
    """
    failure = _MetadataSearchIncomplete("metadata search failed (SERVER_ERROR)")
    port, _ = _port(partner, None, documents_error=failure)

    with pytest.raises(RuntimeError) as excinfo:
        port.documents(dict(_FILTERS))
    assert excinfo.value is failure, (
        "the port must let the store's own exception through untouched — wrapping it "
        "here would hide which of the two failures it was from the layer that decides "
        "whether the delivery is quarantined"
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_partial_upload_refusal_does_not_carry_the_orphan_file_id(partner, tmp_path):
    """⚠ Characterizing a GAP, not an intended behaviour. Tracked as #364.

    This is the case the port exists for: the file uploaded, the metadata document did
    not, and the store returned ``success=False``. pipeline-core supplies the orphan's
    id in that result — ``data={"file_id": uploaded_file_id, "file_data": ...}`` with
    ``code="PARTIAL_SUCCESS"`` (``modules/appwrite/file.py:2241-2248``, installed
    3.3.5) — and the port's refusal **drops it**, naming only the filename and the
    store's error text.

    So the operator is told an orphan exists and is not told which file it is, although
    the id was in the result the refusal was built from. Finding it then means listing
    the bucket and matching by name and timestamp.

    This test asserts today's behaviour so the gap is visible and so that closing it
    will show up as a deliberate change here rather than as a surprise. It does not
    assert that the behaviour is right. #360 adds tests only; the fix is #364.
    """
    orphan = _Result(
        success=False,
        data={"file_id": _UPLOADED_ID, "file_data": {"name": "artifact.parquet"}},
        error="File uploaded but metadata storage failed: table not found",
        code="PARTIAL_SUCCESS",
    )
    port, _ = _port(partner, orphan)

    with pytest.raises(RuntimeError) as excinfo:
        _upload(port, tmp_path)
    message = str(excinfo.value)

    assert "orphan" in message, "the refusal does say an orphan may exist"
    assert "artifact.parquet" in message, "and it does name the file by filename"
    assert _UPLOADED_ID not in message, (
        "RECORDED GAP (#364): the orphan's file id is present in the store's result and "
        "absent from the refusal built out of it. If this assertion starts failing "
        "because the id is now included, that is the improvement #364 asks for — delete "
        "this assertion and assert its presence instead."
    )
