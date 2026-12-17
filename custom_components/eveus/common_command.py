"""Command handling for Eveus integration."""
import logging
import asyncio
import contextlib
import json
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from typing import Any, Final

import aiohttp
from homeassistant.exceptions import ConfigEntryAuthFailed

from .const import ERROR_LOG_RATE_LIMIT
from ._payload import PayloadError
from .client import (
    COMMAND_TIMEOUT_OBJ,
    UnknownOutcome,
    UnreadableReply,
    post_ocpp_event,
    post_page_event,
)
from .reve import FAMILY_CLASSIC, FAMILY_REVE, STOP_COMMAND, ReveCommandUnsupported
from .utils import RateLog

_COMMAND_TIMEOUT_OBJ: aiohttp.ClientTimeout = COMMAND_TIMEOUT_OBJ

_LOGGER = logging.getLogger(__name__)

# Both firmware generations use minutes since midnight, amps, and kWh.
LEGACY_SCHEDULE_NAMES: Final[dict[str, str]] = {
    "sh1Start": "startSchedule1",
    "sh1Stop": "stopSchedule1",
    "sh1CurrentValue": "currentSchedule1",
    "sh1EnergyValue": "energySchedule1",
    "sh2Start": "startSchedule2",
    "sh2Stop": "stopSchedule2",
    "sh2CurrentValue": "currentSchedule2",
    "sh2EnergyValue": "energySchedule2",
}
_LEGACY_COMMAND_NAMES: Final[dict[str, str]] = {
    "oneCharge": "one_charge",
    **LEGACY_SCHEDULE_NAMES,
}

# The 1.x page posts groundCtrl 2 for on and 1 for off; 3.x uses 1 and 0.
_LEGACY_COMMAND_VALUES: Final[dict[str, dict[int, int]]] = {
    "groundCtrl": {1: 2, 0: 1},
}

# Retry transient command failures a couple of times before giving up.
# Most failed-toggle reports are single-packet WiFi loss, not real device
# rejections, so a tiny backoff window dramatically improves perceived
# reliability without making real failures slow to surface.
_COMMAND_RETRY_ATTEMPTS = 2
# CommandManager.last_failure for a REVE GraphQL write that got no reply.
REVE_NOT_ANSWERING = "reve_not_answering"
REVE_RELEASE_PARTIAL = "reve_release_partial"
# A REVE write the charger's own limit rules refused after it had queued.
REVE_REFUSED = "reve_refused"
# The REVE interface answered with a body that is no GraphQL reply.
REVE_BAD_REPLY = "reve_bad_reply"
# It answered with a permanent HTTP error (404, 403, ...): no outage.
REVE_REQUEST_REFUSED = "reve_request_refused"
_COMMAND_RETRY_BACKOFF: tuple[float, ...] = (0.5, 1.5)
_COMMAND_RETRY_JITTER = 0.25


class CommandManager:
    """Manage command execution with rate limiting and error handling."""

    def __init__(self, updater) -> None:
        """Initialize command manager."""
        self._updater = updater
        # Commands go out in the order they were given (asyncio.Lock wakes its
        # waiters first-in, first-out): two writes to one flag, such as Stop on
        # and an older Stop off, must not swap places.
        self._lock = asyncio.Lock()
        # None = no command sent yet. A 0 sentinel was unsafe once timing moved
        # to the monotonic clock: right after boot monotonic() can be < 1, making
        # the first command sleep up to a second for no reason.
        self._last_command_time: float | None = None
        self._consecutive_failures = 0
        self._error_log = RateLog()
        # Why the last command failed, when it is something the user should
        # be told rather than "the charger did not accept it". Whether the
        # attempt went to REVE's GraphQL decides it.
        self._last_failure: str | None = None
        self._refusal: str | None = None
        self._graphql_write = False
        self._reply_lost = False

    @property
    def consecutive_failures(self) -> int:
        """Return consecutive command failures."""
        return self._consecutive_failures

    @property
    def last_failure(self) -> str | None:
        """``REVE_NOT_ANSWERING`` when the last command was a REVE GraphQL
        write that got no usable reply after its retries, else ``None``."""
        return self._last_failure

    @property
    def last_refusal(self) -> str | None:
        """The reason REVE's limit rules gave when ``last_failure`` is
        ``REVE_REFUSED``, else ``None``."""
        return self._refusal

    @property
    def reply_lost(self) -> bool:
        """Whether the last command was sent but its outcome is unknown: no
        reply after the retries, or cancelled mid-request. The charger may
        have applied it. A refusal, a rejected request or a veto is not that."""
        return self._reply_lost

    def _should_log_error(self) -> bool:
        """Rate limit error logging."""
        return self._error_log.should_log(ERROR_LOG_RATE_LIMIT)

    async def _sleep_backoff(self, attempt: int) -> None:
        """Wait the per-attempt backoff window (with jitter) before retrying."""
        delay = _COMMAND_RETRY_BACKOFF[attempt] + random.uniform(0, _COMMAND_RETRY_JITTER)
        await asyncio.sleep(delay)

    @contextlib.asynccontextmanager
    async def _queued(self) -> AsyncIterator[None]:
        """Hold the command lock. A command cancelled while it waits, for the
        lock or in the spacing pause, sent nothing, so it does not pass on the
        previous command's lost reply."""
        try:
            await self._lock.acquire()
        except asyncio.CancelledError:
            self._reply_lost = False
            raise
        self._reply_lost = False
        try:
            yield
        finally:
            self._lock.release()

    async def send_command(
        self,
        command: str,
        value: Any,
        *,
        retry: bool = True,
        extra: dict[str, Any] | None = None,
        preflight: Callable[[], bool] | None = None,
    ) -> bool:
        """Send command with rate limiting, retry/backoff, and error handling.

        ``extra`` adds sibling form fields to the same request. Some firmware
        settings (e.g. OCPP) are only honored when several fields are written
        together as one "save" form, not as a bare single-field write.

        ``preflight`` is re-evaluated inside the command lock immediately before
        every attempt, including each retry: a command that was valid when
        queued can stop being so while it waits behind another command or a
        backoff. A rejection returns False without a POST, a retry or a failure
        count — nothing went wrong on the network.
        """
        if getattr(self._updater, "write_profile_pending", False) is True:  # pragma: no mutate - only test doubles lack the property
            # 1.x and newer firmware take different forms: nothing is sent on a guess.
            self._last_failure = REVE_REFUSED
            self._refusal = self._updater.command_refusal(command)
            return False
        async with self._queued():
            # Rate limit: minimum 1 second between commands. Monotonic clock so a
            # backward wall-clock step (NTP correction, manual set, VM resume)
            # can't make `time_since_last` negative and stall every command for
            # minutes while holding the command lock. The [0, 1] clamp stays as a
            # cheap guard against any residual edge. The first command (no prior
            # timestamp) is never spaced.
            if self._last_command_time is not None:
                time_since_last = time.monotonic() - self._last_command_time
                if time_since_last < 1:
                    await asyncio.sleep(max(0.0, min(1.0, 1 - time_since_last)))

            # Only a mutation attempt paces the next command.
            attempted = False
            self._last_failure = None
            self._refusal = None
            self._graphql_write = False  # pragma: no mutate - False and None are equally falsy; the flag is only read for truthiness
            # Unknown until a reply, a definite rejection or a veto settles it.
            settled = False  # pragma: no mutate - False and None are equally falsy; only `not settled` reads it
            follow_up: Callable[[], Awaitable[None]] | None = None
            permanent_http_error = False  # pragma: no mutate - False and None are equally falsy; only read as a condition

            def begin_attempt() -> bool:
                nonlocal attempted
                if preflight is not None and not preflight():
                    return False
                attempted = True
                return True

            # REVE reads the current charging command before writing Stop.
            # Attribute a Stop to its preflight only after that read completes.
            guarded_reve_stop = (
                preflight is not None
                and command == STOP_COMMAND
                and value == 1
                and getattr(self._updater, "firmware_family", FAMILY_CLASSIC) == FAMILY_REVE
            )
            post = self._post_command
            if guarded_reve_stop:
                post = partial(post, preflight=begin_attempt)
            try:
                last_error: Exception | None = None
                retry_attempts = _COMMAND_RETRY_ATTEMPTS if retry else 0
                for attempt in range(retry_attempts + 1):  # pragma: no mutate - equivalent: both break conditions below always fire at attempt<=retry_attempts, so a larger range upper bound is unreachable dead code
                    if not guarded_reve_stop and not begin_attempt():
                        return False
                    try:
                        if follow_up is None:
                            result = await post(command, value, extra)
                            if isinstance(result, bool):
                                if result or not guarded_reve_stop:
                                    settled = True
                                return result
                            # The first write was acknowledged. Any retry
                            # belongs to the follow-up alone.
                            settled = True
                            follow_up = result
                        await follow_up()
                        follow_up = None
                        self._consecutive_failures = 0
                        settled = True
                        return True
                    except aiohttp.ClientResponseError as err:
                        if err.status == 401:
                            settled = True
                            self._consecutive_failures += 1
                            raise ConfigEntryAuthFailed(
                                "Eveus charger rejected credentials"  # pragma: no mutate - pure exception-message text, no code observes the wording
                            ) from err
                        # Permanent client/server-routing errors won't fix
                        # themselves: don't burn the retry budget on them.
                        if err.status not in (408, 425, 429, 500, 502, 503, 504):
                            last_error = err
                            settled = True
                            permanent_http_error = True
                            break
                        last_error = err
                        if attempt >= retry_attempts:
                            break
                        await self._sleep_backoff(attempt)
                    except (
                        aiohttp.ClientConnectorError,
                        aiohttp.ClientError,
                        asyncio.TimeoutError,
                    ) as err:
                        last_error = err
                        if attempt >= retry_attempts:
                            break
                        await self._sleep_backoff(attempt)

                self._consecutive_failures += 1
                if self._graphql_write:
                    # A refusal is a reply (GraphQLError, the path below);
                    # this is a server that timed out or answered HTTP 5xx,
                    # or a permanent HTTP error that no wait will cure.
                    self._last_failure = (
                        REVE_REQUEST_REFUSED if permanent_http_error else REVE_NOT_ANSWERING
                    )
                if self._consecutive_failures <= 5 and self._should_log_error():
                    # Log only the error type — ClientResponseError.__str__ embeds
                    # the request URL (the charger host), which we scrub elsewhere.
                    _LOGGER.debug(
                        "Command %s failed: %s",
                        command, type(last_error).__name__
                    )
                return False

            except ConfigEntryAuthFailed:
                raise
            except Exception as err:
                # A refusal is a reply, and the rest broke before the wire,
                # except a reply that came back unreadable: the request did
                # reach the charger, so its result is read back like a lost one.
                unreadable = self._graphql_write and isinstance(
                    err, (UnreadableReply, UnknownOutcome, PayloadError, json.JSONDecodeError)
                )
                settled = not unreadable
                self._consecutive_failures += 1
                if isinstance(err, ReveCommandUnsupported):
                    self._note_refusal(command)
                elif unreadable:
                    self._last_failure = (
                        REVE_NOT_ANSWERING if isinstance(err, UnknownOutcome) else REVE_BAD_REPLY
                    )
                if self._should_log_error():
                    _LOGGER.debug(
                        "Command %s unexpected error: %s",
                        command,
                        type(err).__name__,
                    )
                return False
            finally:
                self._reply_lost = attempted and not settled
                if attempted:
                    self._last_command_time = time.monotonic()
                if follow_up is not None:
                    self._last_failure = REVE_RELEASE_PARTIAL
                    if not self._updater._shutting_down:
                        self._updater._schedule_post_command_refresh()

    def _note_refusal(self, command: str) -> None:
        """Keep the reason when the write was refused by REVE's limit rules
        (the window closed while the command waited in the queue)."""
        refusal = getattr(self._updater, "command_refusal", None)
        reason = refusal(command) if callable(refusal) else None
        if isinstance(reason, str):
            self._last_failure = REVE_REFUSED
            self._refusal = reason

    async def _post_command(
        self, command: str, value: Any, extra: dict[str, Any] | None = None,
        *, preflight: Callable[[], bool] | None = None,
    ) -> bool | Callable[[], Awaitable[None]]:
        """Send one attempt and return success or a pending REVE follow-up."""
        # Re-check shutdown INSIDE the command lock, immediately before the POST.
        # The network layer's pre-lock check can pass while this command waits its
        # turn behind another (rate-limit spacing + retry backoff); shutdown can
        # begin in that window. Without this recheck a queued/retrying command
        # would still mutate the charger after the entry has torn down.
        if getattr(self._updater, "_shutting_down", False):
            return False
        session = self._updater.get_session()

        # A callable value is resolved here, inside the command-manager critical
        # section immediately before the POST (and freshly on each retry), so a
        # time-sensitive value (e.g. the Sync Time timestamp) reflects send time
        # rather than the moment the command was queued behind the lock.
        if callable(value):
            value = value()
        # REVE keeps a few settings only in GraphQL.
        route = getattr(self._updater, "reve_command_route", None)
        write = route(command) if route is not None else None
        if write is not None:
            self._graphql_write = True
            follow_up = await (
                write(value, preflight=preflight) if preflight is not None else write(value)
            )
            if follow_up is False:
                return False
            if follow_up is not None:
                return follow_up
            self._consecutive_failures = 0
            return True

        ocpp_saved = False
        if (
            command == "ocppEnabled"
            and getattr(self._updater, "firmware_family", FAMILY_CLASSIC) == FAMILY_CLASSIC
        ):
            # The web page of Wi-Fi firmware R3.05.6 saves OCPP through /ocppEvent
            # (issue #24); /pageEvent below is the form verified on 1P R3.05.5.
            # Both set the same value, so the order is safe.
            try:
                await post_ocpp_event(
                    session,
                    self._updater.url_for("/ocppEvent"),
                    auth=self._updater.basic_auth,
                    timeout=_COMMAND_TIMEOUT_OBJ,
                    value=value,
                )
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                _LOGGER.debug("OCPP form write failed: %s", type(err).__name__)
            else:
                ocpp_saved = True
            if getattr(self._updater, "_shutting_down", False):  # pragma: no mutate - a False or None default are both falsy
                if ocpp_saved:
                    self._consecutive_failures = 0
                return ocpp_saved

        # Firmware 1.x gets exactly what its own web page posts: the setting
        # named in a pageEvent header and only <cmd>=<value> in the body. Newer
        # firmware keeps the body form verified live on R3.05.5.
        legacy = getattr(self._updater, "is_legacy_firmware", False) is True  # pragma: no mutate - a False or None default both fail `is True`
        if legacy:
            value = _LEGACY_COMMAND_VALUES.get(command, {}).get(value, value)
            command = _LEGACY_COMMAND_NAMES.get(command, command)
        fields = {command: value} if legacy else {"pageevent": command, command: value}
        if extra:
            fields.update(extra)
        # No on_unauthorized: a command has no reauth path of its own, so the
        # 401 surfaces for send_command to map if neither write succeeded.
        try:
            await post_page_event(
                session,
                self._updater.url_for("/pageEvent"),
                auth=self._updater.basic_auth,
                timeout=_COMMAND_TIMEOUT_OBJ,
                fields=fields,
                selector_header=command if legacy else None,
            )
        except (aiohttp.ClientError, asyncio.TimeoutError):
            if not ocpp_saved:
                raise
        self._consecutive_failures = 0
        return True
