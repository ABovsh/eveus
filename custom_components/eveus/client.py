"""The one way this integration talks to an Eveus charger.

The coordinator polls ``/main`` and probes firmware via ``/init``. The config flow
validates setup, and commands use ``/pageEvent``, ``/ocppEvent`` or REVE's local
``/graphql`` endpoint. The original call sites used to spell out the transport
rules themselves — opt out of redirects, reject a 3xx rather than follow it, raise on an
HTTP error, cap the body, decode it leniently, then JSON-decode — and that
divergence is why setup once ran on a shorter timeout than steady-state
polling, the one moment a struggling charger most needs patience.

Those rules live here now, and the timeout objects with them. What a 401
*means* deliberately does not: polling hands it to Home Assistant's reauth
flow, setup turns it into a form error, and a command lets it surface as an
HTTP error for its own handler to map. So the caller passes
``on_unauthorized`` and the transport asks instead of deciding.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlencode

import aiohttp

from ._payload import raise_for_redirect, read_json_capped
from .const import COMMAND_TIMEOUT, GRAPHQL_TIMEOUT, UPDATE_TIMEOUT

# Built once and shared, so the poll and the setup validation cannot drift onto
# two different budgets again.
UPDATE_TIMEOUT_OBJ: aiohttp.ClientTimeout = aiohttp.ClientTimeout(total=UPDATE_TIMEOUT)
COMMAND_TIMEOUT_OBJ: aiohttp.ClientTimeout = aiohttp.ClientTimeout(total=COMMAND_TIMEOUT)
GRAPHQL_TIMEOUT_OBJ: aiohttp.ClientTimeout = aiohttp.ClientTimeout(total=GRAPHQL_TIMEOUT)

_FORM_HEADERS = {"Content-type": "application/x-www-form-urlencoded"}
_GRAPHQL_HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}


class GraphQLError(ValueError):
    """The charger answered ``/graphql``, but not with a usable result.

    A ``ValueError`` so the poll and command paths treat it exactly like a
    malformed ``/main`` body.
    """

    def __init__(self, message: str, *, data: Any = None, errors: Any = None) -> None:
        super().__init__(message)
        self.data = data
        self.errors = errors


class UnreadableReply(GraphQLError):
    """The charger answered ``/graphql`` with a body that is no GraphQL reply
    (not an object, or without ``data``): not a refusal, which is a reply."""


class UnknownOutcome(GraphQLError):
    """A write went out, but nothing that would say whether it took effect
    answered: not a refusal, so it is read back like a lost reply."""


def basic_auth(username: str, password: str) -> aiohttp.BasicAuth | None:
    """The charger's Basic Auth, or ``None`` to send no credentials at all:
    REVE has no web-interface password, and ``/main`` answers without one."""
    if not username and not password:
        return None
    return aiohttp.BasicAuth(username, password)


@asynccontextmanager
async def charger_post(
    session: Any,
    url: str,
    *,
    auth: aiohttp.BasicAuth | None,
    timeout: aiohttp.ClientTimeout | None,
    data: Any = None,
    headers: dict[str, str] | None = None,
    on_unauthorized: Callable[[], None] | None = None,
):
    """POST to the charger and yield a response that already passed the checks.

    ``allow_redirects=False`` keeps credentials and command forms from reaching
    another origin; aiohttp then returns the 3xx itself, which
    ``raise_for_status`` accepts, so ``raise_for_redirect`` turns it into the
    error every caller's HTTP handling already covers.

    ``on_unauthorized`` runs on a 401 *before* the status check and is expected
    to raise the caller's own exception. Without it a 401 continues as an
    ordinary ``ClientResponseError``.

    Yields the open response, so a caller that needs the body's provenance (the
    config flow logs the media type to tell an HTML login page from malformed
    JSON) can read it here rather than re-implementing the request.
    """
    async with session.post(
        url,
        auth=auth,
        timeout=timeout,
        data=data,
        headers=headers,
        allow_redirects=False,
    ) as response:
        if response.status == 401 and on_unauthorized is not None:
            on_unauthorized()
        raise_for_redirect(response)
        response.raise_for_status()
        yield response


async def fetch_json(
    session: Any,
    url: str,
    *,
    auth: aiohttp.BasicAuth | None,
    timeout: aiohttp.ClientTimeout | None,
    on_unauthorized: Callable[[], None] | None = None,
) -> Any:
    """POST and return the decoded JSON body, capped and leniently decoded.

    Serves ``/main`` and ``/init`` alike: they differ only in the path, which
    the caller builds, so one function is the whole of both.
    """
    async with charger_post(
        session, url, auth=auth, timeout=timeout, on_unauthorized=on_unauthorized
    ) as response:
        return await read_json_capped(response)


async def post_page_event(
    session: Any,
    url: str,
    *,
    auth: aiohttp.BasicAuth | None,
    timeout: aiohttp.ClientTimeout | None,
    fields: dict[str, Any],
    selector_header: str | None = None,
) -> None:
    """Write a ``/pageEvent`` form; returns on success, raises otherwise.

    ``selector_header`` names the setting in a ``pageEvent`` header, the form
    the firmware 1.x web page posts. The body is not read: the firmware
    answers a write with its web UI, and nothing in it is worth the bytes.
    """
    headers = dict(_FORM_HEADERS)
    if selector_header is not None:
        headers["pageEvent"] = selector_header
    async with charger_post(
        session,
        url,
        auth=auth,
        timeout=timeout,
        data=urlencode(fields),
        headers=headers,
    ):
        return


async def post_ocpp_event(
    session: Any,
    url: str,
    *,
    auth: aiohttp.BasicAuth | None,
    timeout: aiohttp.ClientTimeout | None,
    value: Any,
) -> None:
    """Write the OCPP toggle in the form used by the charger's web UI."""
    async with charger_post(
        session,
        url,
        auth=auth,
        timeout=timeout,
        data=urlencode({"ocppEnabled": value}),
        headers={**_FORM_HEADERS, "pageEvent": "ocppEnabled"},
    ):
        return


async def post_graphql(
    session: Any,
    url: str,
    *,
    auth: aiohttp.BasicAuth | None,
    operation: str,
    document: str,
    variables: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one GraphQL operation and return its ``data`` object.

    Only fixed documents are ever sent (the caller passes a module constant and
    plain ``variables``), copied from the charger maker's own apps. The REVE
    server silently drops a field it does not know and answers 500 to a body
    without ``operationName`` (checked 2026-10-16), so a missing key in the
    reply may mean an unknown field; building no query text at runtime keeps
    every document one the server is known to answer.
    """
    body = json.dumps(
        {"operationName": operation, "variables": variables or {}, "query": document}
    )
    async with charger_post(
        session,
        url,
        auth=auth,
        timeout=GRAPHQL_TIMEOUT_OBJ,
        data=body,
        headers=dict(_GRAPHQL_HEADERS),
    ) as response:
        result = await read_json_capped(response)
    if not isinstance(result, dict):
        raise UnreadableReply("GraphQL reply is not an object")  # pragma: no mutate - message text; only the exception type is ever logged
    data = result.get("data")
    if errors := result.get("errors"):
        raise GraphQLError(
            "GraphQL reply reports errors",  # pragma: no mutate - message text; only the exception type is ever logged
            data=data,
            errors=errors,
        )
    if not isinstance(data, dict):
        raise UnreadableReply("GraphQL reply has no data")  # pragma: no mutate - message text; only the exception type is ever logged
    return data
