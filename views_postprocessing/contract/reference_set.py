"""The data factory's reference set, fetched for one delivery (#384).

views-datafactory serves, beside its store (``…/grid.zarr``), a folder ``…/reference/``
holding the tables it counts from the events themselves: recorded deaths per country
(``country_month.csv``) and per province (``admin1_month.parquet``), the two name tables
for their codes, and ``index.json``, which states the build they were made with. There is
no client function for them (views-datafactory ADR-054), so this module reads the files
over HTTP with the same ``~/.netrc`` entry as the store.

One responsibility: fetch bytes and the store's build facts. It judges nothing; what the
files must agree on is ``contract/history_tables.py``'s to decide.
"""

from __future__ import annotations

import base64
import json
import logging
import urllib.request
from dataclasses import dataclass
from netrc import NetrcParseError, netrc
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

REFERENCE_DIR = "reference"
INDEX = "index.json"
COUNTRY_TABLE = "country_month.csv"
ADMIN1_TABLE = "admin1_month.parquet"
COUNTRY_NAMES = "gaul0_countries.csv"
ADMIN1_NAMES = "gaul1_admin1.csv"
FILES = (INDEX, COUNTRY_TABLE, ADMIN1_TABLE, COUNTRY_NAMES, ADMIN1_NAMES)

_TIMEOUT_SECONDS = 120


class ReferenceSetUnavailable(RuntimeError):
    """A file of the reference set, or the store's attributes, could not be read."""


@dataclass(frozen=True)
class BuildFacts:
    """What names one build of the data factory: the code that wrote it, the data it read,
    the contract it follows, and the last complete month of recorded deaths (UCDP)."""

    contract_version: str
    build_commit: str
    source_digest: str
    last_valid_month_id: int


def reference_url(zarr_url: str) -> str:
    """The reference folder beside the store: ``…/grid.zarr`` → ``…/reference``."""
    store = zarr_url.rstrip("/")
    if "/" not in store:
        raise ValueError(f"cannot place the reference set beside the store {zarr_url!r}")
    return store.rsplit("/", 1)[0] + "/" + REFERENCE_DIR


def _get(url: str) -> bytes:
    """One file over HTTP, with the host's ``~/.netrc`` credential when it has one.

    ``add_unredirected_header``: a redirect must not carry the credential to another host
    (the same rule as views-datafactory's own reader, its #388). Messages name the URL,
    which holds no credential.
    """
    request = urllib.request.Request(url)
    try:
        entry = netrc(str(Path.home() / ".netrc")).authenticators(urlparse(url).hostname or "")
    except (FileNotFoundError, NetrcParseError):
        entry = None
    if entry:
        login, _, password = entry
        token = base64.b64encode(f"{login}:{password}".encode()).decode()
        request.add_unredirected_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            return response.read()
    except Exception as exc:  # the cause is named, not chained: some carry the request
        status = getattr(exc, "code", None)
        detail = f"{type(exc).__name__}" + (f", HTTP {status}" if status else "")
        message = f"could not read {url} ({detail})"
        logger.error(message)
        raise ReferenceSetUnavailable(message) from None


def store_build_facts(zarr_url: str) -> BuildFacts:
    """The build facts the store declares in its ``.zattrs``. Raises when one is absent:
    a delivery that carries the tables must be able to say which build it is."""
    if not zarr_url:
        raise ReferenceSetUnavailable("no store is named (zarr_url); the tables sit beside it")
    attrs = json.loads(_get(zarr_url.rstrip("/") + "/.zattrs"))
    missing = [k for k in ("contract_version", "build_commit", "source_digest",
                           "last_valid_month_id") if attrs.get(k) is None]
    if missing:
        raise ReferenceSetUnavailable(f"the store at {zarr_url} declares no {missing}")
    return BuildFacts(
        contract_version=str(attrs["contract_version"]),
        build_commit=str(attrs["build_commit"]),
        source_digest=str(attrs["source_digest"]),
        last_valid_month_id=int(attrs["last_valid_month_id"]),
    )


def fetch(zarr_url: str) -> dict[str, bytes]:
    """Every file of the reference set this delivery reads, by name."""
    base = reference_url(zarr_url)
    return {name: _get(f"{base}/{name}") for name in FILES}
