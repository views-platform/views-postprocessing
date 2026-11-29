"""The audience-connection invariant: a partner's own connection is never the shared shelf.

#327 asks for two connections in one delivery — the shelf read in the shared project with
one key, the audience write in the partner's own project with another — and its clause 2
is the part that needs a mechanism rather than care:

    **No fallback.** If the audience project id or key is missing, refuse — never fall
    back to writing into the shared project. A silent fallback would put CRAF'd's data
    back where FAO's key can read it.

``appwrite_env.assert_env_declared`` already refuses an *absent* name. What it cannot see
is the shape that actually happened: both coordinates **present**, both **resolving to the
same project**, because the audience slot was filled with the shelf's value — or because
the launcher exported one name and not the other and a reader took the nearest match.
That is a fallback with nothing missing, and it is indistinguishable from success at every
later step.

It is also not hypothetical. Until this module existed, ``crafd/managers/crafd.py`` read
``APPWRITE_DATASTORE_PROJECT_ID`` for **both** the shelf and the partner write — two
buckets in one project, not two projects. Arming the delivery in that state would have
published into the shared project while views-crafdapi read only its own, and **three
surfaces would have agreed nothing was delivered**: crafdapi's 503, views-models' liveness
monitor, and an operator looking in the wrong bucket. All three wrong.

**Both halves of a connection are checked, not just the project.** A connection is a
project id *and* a credential, and an Appwrite key authenticates against exactly one
project — so a run holding the audience's project with the shelf's key is as broken as the
collision above, and fails as a 401 deep inside the delivery rather than as a refusal
naming the coordinate. The same copy-paste that fills the audience project slot with the
shelf's value fills the key slot the same way. Credentials are compared and **never
printed, logged or included in a message**; the comparison needs neither.

**Both halves are checked the SAME WAY, which they were not until #368.** The credential
comparison used to be guarded on the operands being non-blank strings, so a blank or
absent key skipped the comparison and fell through to the success log — which then said
*"distinct projects and distinct credentials"* having compared no credentials at all. That
is the self-certifying pass this file already refuses for the shelf project id in as many
words, and it was measured on five input pairs before being fixed (issue #368, register
C-128). A gate whose input is missing reports a refusal or a skip, never a pass.

**Why ``contract/`` and not ``delivery/``.** ADR-012 puts representation-free invariants —
*what makes a delivery valid* — in ``delivery/``, and partner-neutral machinery — *how a
delivery is built* — in ``contract/``. Nothing has been delivered when this refuses, and
no delivered artifact is being judged: what is wrong is the connection the delivery would
be built on. That is the second question, so this lives beside the other build-time
machinery. It is representation-free all the same (four strings and a name: no Appwrite
client, no environment read, no pipeline-core), which is what makes the refusal observable
in a unit test.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AudienceConnection:
    """The two checked, stripped halves of the audience connection.

    Named fields rather than a two-tuple, for the same reason this module's arguments are
    keyword-only: two same-typed strings unpacked positionally transpose in silence, and a
    transposed unpacking would put the credential into the ``X-Appwrite-Project`` header
    and the project id into the auth header. Frozen, because the caller's whole job is to
    pass on the values that were checked rather than values of its own (#368).
    """

    project_id: str
    credential: str


class AudienceIsolationError(ValueError):
    """The audience connection does not address a project of its own.

    A sibling of ``ValueError`` rather than of any delivery error, deliberately: nothing
    has been delivered wrongly when this raises. The *connection* is wrong, and it is
    wrong before a single byte moves — which is the only point at which refusing is free.
    """


def _refuse(message: str) -> None:
    """Log at ERROR and raise — ADR-008 §'Raised structural failures must be logged'.

    Both are required and neither substitutes for the other: the raise halts the run, the
    log is what survives in the launcher's persistent output after the process is gone.
    Without this, a mis-wired connection left the quieter trace of the two — the refusal
    wrote nothing while a *successful* isolation check wrote an INFO line.
    """
    logger.error(message)
    raise AudienceIsolationError(message)


def assert_audience_is_not_the_shelf(
    *,
    audience_project_id: str | None,
    shelf_project_id: str | None,
    audience_credential: str | None,
    shelf_credential: str | None,
    consumer: str,
) -> AudienceConnection:
    """Return the audience connection's two checked, stripped halves — or refuse.

    Every parameter is keyword-only, and that is load-bearing rather than style: the four
    values are same-typed strings read from four similarly spelled coordinates, so a
    positional call site can transpose audience and shelf and still satisfy a *symmetric*
    equality check. The refusal would pass and the delivery would address the shelf. The
    keyword-only marker makes that slip unexpressible, which matters most for the clone
    this module exists to serve (#337).

    Args:
        audience_project_id: value of the audience project coordinate.
        shelf_project_id: value of the shared shelf's project coordinate.
        audience_credential: value of the audience's key slot. Compared, never printed.
        shelf_credential: value of the shelf's key slot. Compared, never printed.
        consumer: the declared consumer name, for the message (e.g. ``"un_crafd"``).

    Returns:
        An ``AudienceConnection`` holding the stripped audience project id and the
        stripped audience credential — the two values that were *checked*. Returning an
        unstripped value would hand the Appwrite client something this function never
        compared: a launcher reading a coordinate out of a file gets a trailing newline,
        the comparison passes on the stripped forms, and the raw value goes into an HTTP
        header to fail as a 404 (project) or a 401 (key) after the whole read and
        transform has run. **Both halves are returned, because until #368 only the
        project was** — the caller re-read the key from the environment, so the stripping
        argument above was made for one half and left open for the other. The caller uses
        the return value rather than re-reading the environment, because a second read is
        a second chance to read the wrong coordinate name.

    Raises:
        AudienceIsolationError: if either project id or either credential is absent,
            blank or not a string, if the two projects are the same, or if the two
            credentials are the same.
    """
    if not isinstance(audience_project_id, str) or not audience_project_id.strip():
        _refuse(
            f"{consumer}: no audience project declared (got {audience_project_id!r}). "
            "The delivery writes into the audience's OWN Appwrite project and reads the "
            "shelf from the shared one; with no audience coordinate there is nowhere to "
            "write that is not the shelf. Refusing rather than falling back (#327 "
            "clause 2) — a fallback would publish where another partner's key can read "
            "it, and the consumer would report an empty endpoint rather than an error."
        )
    if not isinstance(shelf_project_id, str) or not shelf_project_id.strip():
        _refuse(
            f"{consumer}: the shelf project coordinate is absent or blank (got "
            f"{shelf_project_id!r}), so isolation CANNOT BE PROVEN and this refuses "
            "rather than reporting success. A gate whose input is missing must report a "
            "refusal or a skip, never a pass (the polarity C-113 was closed to fix): the "
            "earlier shape of this check compared nothing in exactly this case and then "
            "logged that the two projects were distinct. On the delivery's own path the "
            "shelf coordinate is asserted before this is reached, so reaching it here "
            "means the launcher exported the audience names and not the shelf's."
        )
    if audience_project_id.strip() == shelf_project_id.strip():
        _refuse(
            f"{consumer}: the audience project and the shared shelf resolve to the SAME "
            "project. Both coordinates are present, so nothing is 'missing' — this is "
            "the fallback #327 clause 2 forbids, wearing the costume of a working "
            "configuration. Either the audience slot was filled with the shelf's value, "
            "or the launcher exported one name and not the other. Project ids are "
            "non-secret coordinates, and this message deliberately does NOT print them: "
            "this repository is public and its CI logs are world-readable (register "
            "C-89). Compare the two names in the launcher's environment."
        )
    if not isinstance(audience_credential, str) or not audience_credential.strip():
        _refuse(
            f"{consumer}: the audience key coordinate is absent or blank, so isolation "
            "CANNOT BE PROVEN and this refuses rather than reporting success. Two things "
            "are wrong at once and either alone is enough: there is no credential to "
            "authenticate the audience connection with, and there is nothing to compare "
            "against the shelf's key. The earlier shape of this check skipped the "
            "comparison in exactly this case and then logged that the two credentials "
            "were distinct (#368) — the same polarity C-113 was closed to fix, which the "
            "shelf-project branch of this function already refuses in as many words. A "
            "single space passes an is-it-declared check because it is truthy, so this "
            "is the only place that shape is caught."
        )
    if not isinstance(shelf_credential, str) or not shelf_credential.strip():
        _refuse(
            f"{consumer}: the shelf key coordinate is absent or blank, so isolation "
            "CANNOT BE PROVEN and this refuses rather than reporting success. The "
            "audience key is present, so a run could proceed and fail nowhere — but "
            "nothing has established that the key being written with is not the shelf's, "
            "which is the whole question (#327 clause 2, #368). On the delivery's own "
            "path the shelf coordinate is asserted before this is reached, so reaching "
            "it here means the launcher exported the audience names and not the shelf's."
        )
    if audience_credential.strip() == shelf_credential.strip():
        _refuse(
            f"{consumer}: the audience and the shelf resolve to the SAME credential. The "
            "two projects differ, so the project check above passed — but an Appwrite key "
            "authenticates against exactly one project, so one of these two connections "
            "cannot work and will fail as a 401 somewhere inside the delivery instead of "
            "here. Neither value is printed, and the comparison did not need them: "
            "compare the two key coordinate NAMES in the launcher's environment."
        )
    # Logged at INFO because the delivery's own audit trail should record that it addressed
    # a project of its own — but see C-89: no VALUE is logged, only the fact that the two
    # connections differ. The coordinate NAME is the operator's handle for this.
    #
    # Every word of this line is now earned: reaching it means four values were present
    # and both pairs were compared. Before #368 the credential half of the claim could be
    # reached having compared nothing, which is what made the line a lie rather than a log.
    logger.info(
        "%s: audience connection is isolated from the shared shelf (distinct projects and "
        "distinct credentials, values not logged).",
        consumer,
    )
    return AudienceConnection(
        project_id=audience_project_id.strip(),
        credential=audience_credential.strip(),
    )
