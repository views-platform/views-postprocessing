"""Store construction, called without a manager — register C-40's consequence (a).

C-40's first stated consequence is that *"the FAO logic cannot be instantiated or
unit-tested without the full framework + Appwrite env + viewser."* For the store
construction that was literally true until 2026-08-05: building the production-forecasts
datastore meant calling ``self._prod_forecasts_datastore()``, which meant having a
manager, which meant a views-models path manager and a live environment.

Nothing about that code needed any of it. It read one value out of ``self.configs`` and
assigned a local to ``self.ensemble_path_manager`` that nothing ever read back. Turning
the three store builders into module-level functions with declared arguments removed the
requirement entirely — and this file is the proof, because every test here runs with no
manager instance and with the Appwrite variables explicitly *removed* from the
environment.

**What this does not test.** That a real store connects, or that the credentials work.
That needs the production Appwrite project, which is the only one that exists (A3(h),
answered 2026-08-05) and which **þing-01 D2** forbids *integration* tests against — a
prohibition that is conditional ("until the operator creates one") and that explicitly
**permits read-only preflight validation**. Register C-95: this was cited to þing-02 D2 and
stated unconditionally, which is how a permission was read as a prohibition for weeks. What is testable
offline is the part that was previously untestable at any price: the refusals, their
ordering, and the fact that the environment contract is checked *before* anything is
constructed.
"""

from __future__ import annotations

import pytest

from tests.conftest import PARTNER_PACKAGES

#: Every Appwrite name any partner's builders read. Cleared before each test so a
#: maintainer's populated shell cannot make these pass for the wrong reason — the
#: failure mode a laptop-only run has already produced twice in this repo (C-81).
_APPWRITE_PREFIX = "APPWRITE_"


@pytest.fixture
def no_appwrite_env(monkeypatch):
    """A deliberately empty Appwrite environment."""
    import os

    for name in [k for k in os.environ if k.startswith(_APPWRITE_PREFIX)]:
        monkeypatch.delenv(name, raising=False)


def _managers(partner: str):
    pytest.importorskip(
        "views_pipeline_core",
        reason="the builders construct pipeline-core objects; it is a declared "
        "dependency, so this skip means a broken environment rather than a valid one",
    )
    return __import__(
        f"views_postprocessing.{partner}.managers.{partner}",
        fromlist=["_build_prod_forecasts_store"],
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_builders_are_functions_not_methods(partner):
    """The structural claim C-40's fix rests on. Assert it, do not assume it.

    If these ever migrate back onto the class, every test below would still pass while
    silently requiring a manager again — the guard has to check the shape, not just the
    behaviour.
    """
    import inspect

    module = _managers(partner)
    for name in ("_build_prod_forecasts_store", "_build_partner_store",
                 "_build_partner_read_store", "_partner_appwrite_config"):
        fn = getattr(module, name, None)
        assert fn is not None, (
            f"[{partner}] {name} is gone from the module namespace. If it moved back "
            "onto the manager class, C-40's consequence (a) is back with it."
        )
        assert inspect.isfunction(fn), f"[{partner}] {name} is not a module-level function"
        params = list(inspect.signature(fn).parameters)
        assert "self" not in params, (
            f"[{partner}] {name} takes `self` — it is a method wearing a function's "
            "name, and still cannot be called without a manager."
        )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_a_missing_ensemble_name_is_refused_before_anything_is_built(
    partner, no_appwrite_env
):
    """The launch-config error, raised with no manager and no environment.

    This is the whole point of the extraction in one assertion: the refusal is
    observable by calling a function with an argument.
    """
    module = _managers(partner)
    with pytest.raises(ValueError, match="ensemble"):
        module._build_prod_forecasts_store(None)


@pytest.mark.parametrize("bad", ["", None], ids=["empty-string", "none"])
@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_an_empty_ensemble_name_is_refused_too(partner, bad, no_appwrite_env):
    """`""` and `None` are both "not configured", and both used to reach `configs.get`.

    A launch config with `ensemble: ""` is a plausible typo and must not be treated as
    a name — `EnsemblePathManager("")` would resolve to something, and what it resolves
    to is not this delivery's ensemble.
    """
    module = _managers(partner)
    with pytest.raises(ValueError, match="ensemble"):
        module._build_prod_forecasts_store(bad)


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_environment_contract_is_checked_before_a_store_is_constructed(
    partner, no_appwrite_env
):
    """Ordering, not just presence — and the ordering is the fail-loud guarantee.

    ``assert_env_declared`` must run before ``AppwriteConfig``/``DatastoreModule`` are
    built, so a missing coordinate produces the declared error naming what is absent
    rather than whatever the client raises when handed ``None`` for an endpoint. þing-01
    #134 turned this repo's environment handling from an implicit borrow into a declared
    contract; an unchecked construction path would quietly undo that.

    The error must also name the store, because two different stores read two different
    variable sets and "some Appwrite variable is missing" sends an operator to the wrong
    half of the environment.
    """
    module = _managers(partner)
    with pytest.raises(Exception) as excinfo:
        module._build_prod_forecasts_store("some_ensemble")
    message = str(excinfo.value)
    assert "production_forecasts" in message, (
        f"[{partner}] the refusal does not name which store's environment is "
        f"incomplete: {message!r}"
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_partner_store_names_its_own_environment_when_it_refuses(
    partner, no_appwrite_env
):
    """The outbound store reads a different variable set from the inbound one."""
    module = _managers(partner)
    with pytest.raises(Exception) as excinfo:
        module._partner_appwrite_config(model_path=None)
    assert "datastore" in str(excinfo.value).lower()


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_no_coordinate_value_is_baked_into_the_builders(partner):
    """The repo is PUBLIC and the registry is referenced, never copied (þing-01 S6).

    The builders read every coordinate through ``os.getenv`` by declared NAME. A literal
    bucket id or endpoint appearing here would be a value copy in a public repository —
    the platform's original failure. The repo-wide guard covers this too; asserted at
    the seam as well because this is the file where such a literal would be most
    tempting to paste while debugging.
    """
    import inspect

    module = _managers(partner)
    source = "".join(
        inspect.getsource(getattr(module, name))
        for name in ("_build_prod_forecasts_store", "_partner_appwrite_config",
                     "_build_partner_read_store")
    )
    for line in source.splitlines():
        if "os.getenv(" in line:
            assert "os.getenv(\"APPWRITE_" in line or "os.getenv('APPWRITE_" in line, (
                f"[{partner}] a coordinate is read by something other than a declared "
                f"APPWRITE_ name: {line.strip()!r}"
            )
        assert "https://" not in line or "#" in line.split("https://")[0], (
            f"[{partner}] a literal endpoint appears in the builders: {line.strip()!r}"
        )


# ---------------------------------------------------------------------------
# Characterization: the `model_path` filter semantics (story #361, epic #359).
#
# pipeline-core injects an automatic `name == model_name` filter into every metadata
# search, and this repository suppresses it by setting `model_path = None` on the store
# after construction. The suppression is load-bearing and invisible: nothing about a
# query's text says a filter was added to it.
#
# The rule, in `modules/datastore/datastore.py` — quoted as CODE, with no line numbers:
#
#   self.model_path = appwrite_file_manager_config.path_manager      (the constructor)
#   if hasattr(self.model_path, 'model_name') and self.model_path.model_name:
#       filters["name"] = self.model_path.model_name                 (in the search)
#
# No line numbers, deliberately, for the reason `store_port.upload` gives about its own
# citation: *the file is the claim; its line number moves between releases*. An earlier
# draft of this comment cited them and told the reader that story #361's own citation had
# "moved" — which was reckless in both directions. The lines were read in the copy
# INSTALLED here (3.3.5, confirmed from its dist-info), and this repository DECLARES
# `>=3.6.0` with 3.6.0 in `poetry.lock`. Those are different versions, no 3.6.0 copy
# exists on this machine to check, and so no line number in either version was something
# this file was entitled to assert.
#
# That gap between declared and installed is not incidental to this story — it is
# views-models#757 — and it is the reason the tests below measure the rule by running it
# rather than by quoting a location. Whatever the line numbers are, the assertions fail
# if the behaviour changes.
#
# Why it must be pinned before anything is substituted for the store: a replacement that
# does not reproduce this runs every delivery query UNSCOPED. That is not a crash. The
# forecast shelf holds every model's predictions, so an unscoped query returns other
# models' files, `get_latest_file_id` hands back the newest of those, and the delivery
# reads a file it did not write. Nothing in the result says which model it came from.
# ---------------------------------------------------------------------------


class _FakePathManager:
    """Stands in for ``EnsemblePathManager``: only ``model_name`` is ever read here."""

    def __init__(self, model_name="chrome_box"):
        self.model_name = model_name


class _RecordingDatastore:
    """Stands in for ``DatastoreModule``, reproducing the one line that matters.

    ``model_path`` is taken from the config exactly as the real constructor takes it
    (``datastore.py:262``), so a builder that forgot to clear it afterwards is visible
    here as a non-``None`` attribute rather than as a passing test.
    """

    def __init__(self, appwrite_file_manager_config):
        self.config = appwrite_file_manager_config
        self.model_path = appwrite_file_manager_config.path_manager


def _declare_full_env(monkeypatch, partner):
    """Export every name the partner's own module declares, with fictitious values.

    Built from the module's declared tuples rather than a hand-written list, so a
    coordinate added to the declaration cannot leave this helper quietly incomplete.
    Values are derived from the names, which also satisfies the audience-isolation rule
    for free: two different coordinate names always carry two different values, so the
    audience project and the shelf can never collide by accident here (vpp_018).
    """
    import os

    # Clear FIRST, exactly as `no_appwrite_env` above and `audience_env` in
    # tests/test_audience_isolation.py do, and for the same recorded reason (C-81): a
    # maintainer's populated shell has twice made tests in this repository pass for the
    # wrong reason. Without this, a builder that grew a read of a coordinate NOT in the
    # declaration below would pass here on a developer's machine and fail in CI.
    for existing in [k for k in os.environ if k.startswith(_APPWRITE_PREFIX)]:
        monkeypatch.delenv(existing, raising=False)

    env_mod = __import__(
        f"views_postprocessing.{partner}.appwrite_env", fromlist=["CONNECTION_ENV"]
    )
    # Every public tuple of names the module declares, found by shape rather than by a
    # hand-written list. The previous version named CRAFD_ENV / UNFAO_ENV /
    # AUDIENCE_CONNECTION_ENV explicitly, which is the per-partner enumeration this
    # repository's conftest argues against: a partner adding a new container tuple would
    # have been silently left out.
    names: set[str] = set()
    for attr in dir(env_mod):
        if attr.startswith("_") or not attr.isupper():
            continue
        value = getattr(env_mod, attr)
        if isinstance(value, tuple) and all(
            isinstance(v, str) and v.startswith(_APPWRITE_PREFIX) for v in value
        ):
            names |= set(value)
    assert names, f"[{partner}] found no declared coordinate tuples — wrong module?"
    for name in sorted(names):
        monkeypatch.setenv(name, f"fake-{name.lower()}")


def _recording_managers(monkeypatch, partner):
    """The partner's manager module with ``DatastoreModule`` replaced by the recorder."""
    module = _managers(partner)
    _declare_full_env(monkeypatch, partner)
    monkeypatch.setattr(module, "DatastoreModule", _RecordingDatastore)
    return module


def _takes_a_prepared_config(builder) -> bool:
    """Which of the two partner-builder shapes this is — by parameter, loudly.

    This keys on the parameter NAME, which is fragile, so it refuses to guess rather
    than guessing wrong. A pure rename of crafd's ``config`` parameter would otherwise
    make this return ``False``, which would then produce one actively FALSE diagnosis
    ("crafd no longer takes a prepared config, it must now resolve its own") and three
    ``TypeError``s from calling a keyword-only parameter positionally.
    """
    import inspect

    params = inspect.signature(builder).parameters
    if "config" in params:
        return True
    if "model_path" in params:
        return False
    raise AssertionError(
        f"{builder.__qualname__} takes {list(params)}, which is neither of the two "
        "partner-builder shapes this repository has ('config' for crafd, 'model_path' "
        "for unfao). If a parameter was renamed, update this helper; if the shapes have "
        "genuinely changed, that is the decision #362 asks to be made deliberately."
    )


def _call_partner_builder(builder, module, path_manager):
    """Call a partner store builder, whichever of its two shapes this partner has.

    **The two partners have drifted here, and the drift is deliberate.** CRAF'd's
    builders take an already-prepared ``AppwriteConfig``, so one delivery resolves the
    audience connection once and the read-back verifies the connection the write
    actually used (vpp_018 §3). FAO's take the path manager and build their own config
    each time, because FAO writes into the same project it reads and so has nothing to
    resolve twice. #362 keeps that difference rather than unifying the partners.

    This adapter exists so the characterizations below assert the same behaviour on both
    partners without flattening the difference; the difference itself is asserted
    separately, just below.
    """
    if _takes_a_prepared_config(builder):
        return builder(config=module._partner_appwrite_config(path_manager))
    return builder(path_manager)


def test_the_two_partners_partner_builders_take_different_arguments_on_purpose():
    """Recorded so that unifying them is a visible decision rather than a tidy-up.

    This is the one place the two partner packages are NOT byte-identical clones of each
    other, and #362 — which funnels the six construction sites into one factory per
    partner — says explicitly to keep it. A future reader who notices the asymmetry and
    "fixes" it would be undoing vpp_018 §3 for CRAF'd: the audience connection is
    resolved once per delivery and both the write and the read-back are built from that
    same resolution, which is what makes the read-back verify the connection the write
    used rather than a second, independently resolved one.
    """
    crafd = _managers("crafd")
    unfao = _managers("unfao")
    assert _takes_a_prepared_config(crafd._build_partner_store), (
        "crafd's _build_partner_store no longer takes a prepared config. If it now "
        "resolves its own, the C-94 read-back can no longer prove it checked the same "
        "connection the write used (vpp_018 §3)."
    )
    assert not _takes_a_prepared_config(unfao._build_partner_store), (
        "unfao's _build_partner_store now takes a prepared config. That may be the "
        "right change, but it is a change — #362 records the intent to keep the two "
        "partners' shapes as they are, so make it deliberately and update this test."
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_shelf_read_store_is_built_with_the_name_filter_suppressed(
    partner, monkeypatch
):
    """The inbound store reads the shared shelf, and must not scope by model name.

    The shelf holds every model's forecasts. The delivery asks for a specific
    ensemble's manifest and shards by explicit filters; an injected
    ``name == model_name`` would additionally scope every one of those queries to the
    views-models DIRECTORY name, which equals nothing the delivery is looking for.
    """
    module = _recording_managers(monkeypatch, partner)
    store = module._build_prod_forecasts_store("some_ensemble")
    assert store.model_path is None, (
        f"[{partner}] _build_prod_forecasts_store returned a store that still carries a "
        "model_path, so pipeline-core will inject name==model_name into every metadata "
        "search it performs"
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_partner_read_back_store_is_built_with_the_name_filter_suppressed(
    partner, monkeypatch
):
    """The read-back store asks the question the CONSUMER asks, under the consumer name.

    This is C-77 in one assertion. The read-back verifies that a delivery is findable by
    the declared consumer name — ``un_fao``, ``un_crafd`` — and the views-models
    directory name equals that only by coincidence. With the filter live, the preflight
    would verify the directory name instead, and would pass or fail for a reason
    unrelated to whether the partner can see the delivery.
    """
    module = _recording_managers(monkeypatch, partner)
    store = _call_partner_builder(
        module._build_partner_read_store, module, _FakePathManager()
    )
    assert store.model_path is None, (
        f"[{partner}] the C-94 read-back store still carries a model_path, so its "
        "findability queries would be scoped to the views-models directory name"
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_partner_write_store_deliberately_keeps_its_model_path(partner, monkeypatch):
    """⚠ The asymmetry, recorded because it looks like an omission and is not.

    Four of the six store-construction sites clear ``model_path``; the partner WRITE
    store does not. That is deliberate — the comment at the shelf builder says
    ``model_path`` is used "only for that injection and for uploads", and this store only
    uploads.

    What keeps it harmless is narrower than it looks, and is the thing to know before
    substituting anything: ``upload_data`` falls back to ``self.model_path.model_name``
    when its ``name`` argument is ``None``. So if a caller ever uploaded without a name,
    the artifact would be labelled with the views-models directory name instead of the
    declared consumer name — C-77's hazard, on the write path, where it reaches the
    partner.

    The next test is what stops the name being OMITTED. Read its docstring for what it
    does not stop: a ``None`` or empty name passed explicitly still reaches the fallback,
    and what prevents that today is the call sites, not a guard.
    """
    module = _recording_managers(monkeypatch, partner)
    path_manager = _FakePathManager()
    store = _call_partner_builder(module._build_partner_store, module, path_manager)
    assert store.model_path is path_manager, (
        f"[{partner}] the write store's model_path is no longer the config's path "
        "manager. If it has been cleared, that is a behaviour change, not tidying: "
        "upload_data would then raise AttributeError rather than fall back, for any "
        "caller that omits `name`."
    )


@pytest.mark.parametrize("partner", PARTNER_PACKAGES)
def test_the_upload_port_cannot_omit_the_name_that_the_write_store_would_fall_back_on(
    partner,
):
    """The guard that makes the test above safe: ``name`` cannot be left out.

    ``_ContractStorePort.upload`` declares ``name`` keyword-only with **no default**, so
    an upload that omits it is a ``TypeError`` at the call site rather than an artifact
    labelled with the views-models directory name. A default added here would re-open
    ``upload_data``'s ``model_path.model_name`` fallback silently, which is why this is
    asserted on the signature rather than left to the three call sites.

    **Be precise about what this does and does not prove**, because the test above
    leans on it. It stops the argument being OMITTED, and nothing more:

    - ``name=None`` passed explicitly reaches ``upload_data``'s ``if name is None``
      fallback exactly as an omission would, and the port does not validate the value.
      A call site that read the name out of a mapping and got ``None`` back would
      satisfy this signature and deliver an artifact labelled with the views-models
      directory name.
    - ``name=""`` fails differently again: the fallback does not fire, so the artifact
      is delivered with an EMPTY metadata name, which no consumer query will match.

    What covers both today is separate and is not a mechanism: all three upload call
    sites pass a declared constant — ``contract/wire/sink.py`` builds
    ``{"name": consumer_name, ...}`` once and spreads it over every shard, sidecar and
    manifest, and each partner's historical upload passes its own declared consumer name
    with C-77 named in the comment beside it. So the fallback is unreachable for two
    independent reasons and only one of them is enforced here. Validating the VALUE in
    the port would close the gap properly; that is a behaviour change, so it is not in
    this story.
    """
    import inspect

    module = __import__(
        f"views_postprocessing.{partner}.store_port", fromlist=["_ContractStorePort"]
    )
    name_param = inspect.signature(module._ContractStorePort.upload).parameters["name"]
    assert name_param.default is inspect.Parameter.empty, (
        f"[{partner}] _ContractStorePort.upload.name has acquired a default. An upload "
        "that omits it would be labelled with the views-models directory name via "
        "upload_data's model_path fallback, and delivered to the partner that way."
    )
    assert name_param.kind is inspect.Parameter.KEYWORD_ONLY, (
        f"[{partner}] upload.name is no longer keyword-only, so it can be supplied "
        "positionally and transposed with another same-typed field"
    )


# ---------------------------------------------------------------------------
# The injection itself, driven on the REAL DatastoreModule.
#
# Everything above asserts that this repository's builders clear `model_path`. That is
# only half the story: it says nothing about what clearing it actually prevents. The
# tests below drive pipeline-core's own `get_predictions_by_metadata` and read the
# filters that come out the far side, so the semantics a substitute must reproduce are
# measured rather than described.
#
# This needs no network. `DatastoreModule.__init__` builds an Appwrite client object and
# makes no request, so the whole injection is reachable offline by replacing the file
# manager it holds. That is a PRIVATE attribute and reaching for it is deliberate: the
# alternative is a hand-written stand-in implementing the rule, which would test this
# file's understanding of pipeline-core rather than pipeline-core.
# ---------------------------------------------------------------------------

_PRIVATE_FILE_MANAGER = "_DatastoreModule__appwrite_file_manager"


class _RecordingMetadataManager:
    """Captures the filters that reach the store's metadata search."""

    def __init__(self):
        self.filters = None

    def search_files_by_metadata(self, filters=None, collection_name=None, **kwargs):
        self.filters = dict(filters) if filters else filters
        from views_pipeline_core.modules.appwrite.file import OperationResult

        return OperationResult(success=True, data={"documents": []})


def _real_store_with_recorded_search(path_manager):
    """A real ``DatastoreModule`` whose metadata search is captured instead of sent."""
    pytest.importorskip(
        "views_pipeline_core",
        reason="a declared dependency; a skip here means a broken environment",
    )
    from views_pipeline_core.modules.appwrite.file import AppwriteConfig
    from views_pipeline_core.modules.datastore import DatastoreModule

    config = AppwriteConfig(
        path_manager=path_manager,
        endpoint="https://appwrite.invalid/v1",
        project_id="fake-project",
        credentials="fake-credential",
        auth_method="api_key",
        cache_ttl_hours=24,
        bucket_id="fake-bucket",
        bucket_name="fake_bucket",
        collection_id="fake-collection",
        collection_name="fake_collection",
        database_id="fake-database",
        database_name="fake_database",
    )
    store = DatastoreModule(appwrite_file_manager_config=config)
    assert hasattr(store, _PRIVATE_FILE_MANAGER), (
        "DatastoreModule no longer holds its file manager at "
        f"{_PRIVATE_FILE_MANAGER!r}. pipeline-core has renamed or restructured it, so "
        "this test can no longer intercept the search. Re-read "
        "`modules/datastore/datastore.py` and update the attribute name — do not "
        "weaken these assertions, because the filter injection they measure is still "
        "there and this repository still depends on suppressing it."
    )

    recorder = _RecordingMetadataManager()

    class _FileManager:
        metadata_manager = recorder

    setattr(store, _PRIVATE_FILE_MANAGER, _FileManager())
    return store, recorder


@pytest.mark.parametrize(
    "path_manager, expected_name, why",
    [
        (_FakePathManager("chrome_box"), "chrome_box", "model_name is set and truthy"),
        (_FakePathManager(""), None, "model_name is present but empty, so falsy"),
        (object(), None, "the path manager carries no model_name attribute"),
        (None, None, "model_path is None — what this repository's builders do"),
    ],
)
def test_the_store_injects_a_name_filter_exactly_when_model_path_carries_a_model_name(
    path_manager, expected_name, why
):
    """The rule, measured on the real store rather than restated.

    ``if hasattr(self.model_path, 'model_name') and self.model_path.model_name`` — so
    both halves matter, and the empty-string row is the one a substitute is most likely
    to get wrong: a path manager whose ``model_name`` is ``""`` injects nothing, which
    makes the suppression look like it is working when it is not.
    """
    store, recorder = _real_store_with_recorded_search(path_manager)
    store.model_path = path_manager

    store.get_predictions_by_metadata(filters={"category": "forecast"})

    assert recorder.filters is not None, "the search was never reached"
    if expected_name is None:
        # ABSENT, not present-and-null. `.get("name") == None` would accept both, and
        # they are different outcomes: a `name` key holding `None` scopes every query to
        # `name == None`, which matches nothing — the wrongly-scoped failure this
        # section's header calls the expensive one, wearing the costume of suppression.
        assert "name" not in recorder.filters, (
            f"{why}: no name filter should reach the store at all, but it sent "
            f"{recorder.filters!r}"
        )
    else:
        assert recorder.filters.get("name") == expected_name, (
            f"{why}: expected name={expected_name!r} in the filters that reached the "
            f"store, got {recorder.filters!r}"
        )
    assert recorder.filters["category"] == "forecast", (
        "the caller's own filters must survive the injection"
    )


def test_the_injected_name_overwrites_the_name_the_delivery_asked_for():
    """🔴 The reason the suppression is load-bearing, and it is worse than an extra filter.

    The injection does not merely ADD a scope. It **overwrites** a ``name`` the caller
    supplied: ``filters["name"] = self.model_path.model_name`` runs unconditionally once
    the attribute is truthy, after the caller's filters are already in the dict.

    So a delivery that explicitly asks for ``name="un_fao"`` on a store whose
    ``model_path`` survived would search for the views-models DIRECTORY name instead,
    and get an answer about a different set of files with nothing in the result saying
    so. That is C-77's hazard in its most expensive form: the query that looks most
    specific is the one silently rewritten.

    This is also what makes the four ``model_path = None`` assignments load-bearing
    rather than tidy. Measured here, not argued.
    """
    store, recorder = _real_store_with_recorded_search(_FakePathManager("chrome_box"))

    store.get_predictions_by_metadata(
        filters={"name": "un_fao", "category": "forecast", "type": "manifest"}
    )

    assert recorder.filters["name"] == "chrome_box", (
        "the injection no longer overwrites a caller-supplied name. If pipeline-core "
        "has changed to respect the caller, that is a welcome change and these "
        "assertions should be updated deliberately — but until then the delivery MUST "
        "suppress model_path, and this is the measurement that says why."
    )
    assert recorder.filters["type"] == "manifest", "the other filters are untouched"


def test_a_suppressed_model_path_lets_the_delivery_ask_its_own_question():
    """The other direction: with ``model_path`` cleared, the caller's name survives.

    Both directions are needed. Without this one, a store that dropped the ``name``
    filter altogether — rather than leaving it alone — would satisfy every assertion
    above while making the delivery's queries unscoped in a different way.
    """
    store, recorder = _real_store_with_recorded_search(_FakePathManager("chrome_box"))
    store.model_path = None

    store.get_predictions_by_metadata(
        filters={"name": "un_fao", "category": "forecast"}
    )

    assert recorder.filters == {"name": "un_fao", "category": "forecast"}, (
        "with model_path cleared the store must forward exactly the delivery's own "
        f"filters, neither rewritten nor dropped; got {recorder.filters!r}"
    )
