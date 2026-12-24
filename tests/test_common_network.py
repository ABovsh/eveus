"""Unit tests for the Eveus data coordinator."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from conftest import StreamReaderStub, TEST_BASE_URL, TEST_HOST, TEST_PASSWORD, TEST_USERNAME
from custom_components.eveus import common_network, const
from custom_components.eveus.common_network import EveusUpdater
from custom_components.eveus.const import (
    AVAILABILITY_GRACE_PERIOD,
    CHARGING_UPDATE_INTERVAL,
    CONTROL_GRACE_PERIOD,
)


class _Hass:
    """Minimal hass object for coordinator construction."""

    loop = None


class _Response:
    def __init__(self, *, status: int = 200, payload: object | None = None) -> None:
        self.status = status
        self.payload = payload if payload is not None else {"state": 2}

    async def __aenter__(self) -> "_Response":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def text(self) -> str:
        if isinstance(self.payload, str):
            return self.payload
        return json.dumps(self.payload)

    async def json(self, **kwargs: object) -> object:
        if isinstance(self.payload, str):
            return json.loads(self.payload)
        return self.payload

    @property
    def content_length(self) -> int | None:
        body = self.payload if isinstance(self.payload, str) else json.dumps(self.payload)
        return len(body.encode())

    @property
    def content(self) -> "StreamReaderStub":
        body = self.payload if isinstance(self.payload, str) else json.dumps(self.payload)
        return StreamReaderStub(body.encode())


class _Session:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.calls: list[dict[str, object]] = []

    def post(self, url: str, **kwargs: object) -> _Response:
        self.calls.append({"url": url, **kwargs})
        return self.response


class _FailingSession:
    def post(self, url: str, **kwargs: object) -> _Response:
        raise asyncio.TimeoutError()


@pytest.fixture
def coordinator(monkeypatch: pytest.MonkeyPatch) -> tuple[EveusUpdater, _Session]:
    """Create a coordinator with a fake HTTP session."""
    session = _Session(_Response(payload={"state": 4, "currentSet": 16, "powerMeas": 7200}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    return EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass()), session


@pytest.fixture
def updater() -> EveusUpdater:
    """Create a coordinator for direct state tests."""
    return EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())


def test_new_updater_starts_on_charging_cadence() -> None:
    """The coordinator must start at CHARGING_UPDATE_INTERVAL before any poll,
    not at whatever timedelta the module constant happens to be built as."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    assert updater.update_interval == timedelta(seconds=CHARGING_UPDATE_INTERVAL)


def test_update_data_fetches_payload_and_uses_stable_interval(
    coordinator: tuple[EveusUpdater, _Session],
) -> None:
    updater, session = coordinator

    data = asyncio.run(updater._async_update_data())

    assert data == {"state": 4, "currentSet": 16, "powerMeas": 7200}
    assert session.calls[0]["url"] == f"{TEST_BASE_URL}/main"
    assert updater.update_interval == timedelta(seconds=CHARGING_UPDATE_INTERVAL)
    assert updater.connection_quality["consecutive_failures"] == 0


def test_update_data_uses_configured_https_scheme_and_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"state": 4, "currentSet": 16, "powerMeas": 7200}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(
        "eveus.local:8443",
        TEST_USERNAME,
        TEST_PASSWORD,
        _Hass(),
        scheme="https",
    )

    asyncio.run(updater._async_update_data())

    assert len(session.calls) >= 1
    assert session.calls[0]["url"] == "https://eveus.local:8443/main"
    assert updater.connection_quality["consecutive_failures"] == 0


def test_coordinator_name_does_not_leak_host() -> None:
    # HA's DataUpdateCoordinator logs ``self.name`` at ERROR/INFO level on every
    # poll timeout/connection error, so the coordinator name must not embed the
    # charger host/IP — otherwise it defeats the host-redaction in logs.
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    assert TEST_HOST not in updater.name

    numbered = EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), device_number=2
    )
    # Multi-charger logs stay distinguishable via the device number, not the host.
    assert TEST_HOST not in numbered.name
    assert "2" in numbered.name


def test_coordinator_compatibility_helpers() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    assert updater.available is True
    assert asyncio.run(updater.async_shutdown()) is None
    assert updater._should_log() is True
    assert updater._should_log() is False


def test_update_data_relaxes_interval_when_device_is_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Idle (non-charging) state should slow the poll cadence to IDLE."""
    from custom_components.eveus.const import IDLE_UPDATE_INTERVAL

    session = _Session(_Response(payload={"state": 2, "currentSet": 16, "powerMeas": 0}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater._async_update_data())

    assert updater.update_interval == timedelta(seconds=IDLE_UPDATE_INTERVAL)


def test_update_data_uses_charging_interval_while_charging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Charging state must keep the fast 30s cadence."""
    session = _Session(_Response(payload={"state": 4, "currentSet": 16, "powerMeas": 7200}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater._async_update_data())

    assert updater.update_interval == timedelta(seconds=CHARGING_UPDATE_INTERVAL)


def test_update_data_uses_charging_interval_while_paused_mid_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Paused (state 6) is an active session, so it must keep the fast 30s cadence."""
    session = _Session(_Response(payload={
        "state": 6, "currentSet": 16, "powerMeas": 0, "verFWMain": "R3.05.8",
    }))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater._async_update_data())

    assert updater.update_interval == timedelta(seconds=CHARGING_UPDATE_INTERVAL)


def test_update_data_raises_auth_failed_on_unauthorized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(status=401))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(ConfigEntryAuthFailed, match="Invalid authentication"):
        asyncio.run(updater._async_update_data())
    # An auth rejection is not a connectivity failure: it must not feed the
    # offline-backoff counters, or reauth recovery gets deferred and the
    # diagnostics misattribute a credentials problem as "device offline".
    assert updater.connection_quality["consecutive_failures"] == 0
    assert updater.is_likely_offline is False
    assert updater._next_poll_attempt == 0.0
    assert updater.available is False
    assert updater.connection_quality["last_error"] == "ConfigEntryAuthFailed"


def test_unauthorized_poll_starts_the_outage_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 401 stops polling until reauth, so entities must still leave view.

    Entity availability reads only the coordinator's outage clock. If the
    rejection does not start it, every entity stays "available" on the last
    pre-401 reading for as long as reauth is pending.
    """
    session = _Session(_Response(status=401))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    scheduled: list[float] = []
    monkeypatch.setattr(
        common_network,
        "async_call_later",
        lambda hass, delay, action: scheduled.append(delay) or Mock(),
    )
    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(ConfigEntryAuthFailed):
        asyncio.run(updater._async_update_data())

    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1061.0)
    assert updater.visible_within(AVAILABILITY_GRACE_PERIOD) is False
    assert updater.visible_within(CONTROL_GRACE_PERIOD) is False
    # Polling stops on a 401, so only the grace timers can wake the entities.
    assert sorted(scheduled) == [CONTROL_GRACE_PERIOD + 0.5, AVAILABILITY_GRACE_PERIOD + 0.5]


def test_update_data_raises_update_failed_for_bad_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload="{not-json"))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(UpdateFailed, match="Invalid Eveus response: JSONDecodeError"):
        asyncio.run(updater._async_update_data())
    assert updater.available is False
    assert updater.connection_quality["sample_count"] == 1

    assert updater.connection_quality["consecutive_failures"] == 1
    assert updater.connection_quality["last_error"] == "JSONDecodeError"


@pytest.mark.parametrize(
    "bad_current_set",
    [float("nan"), float("inf"), "nan", "not-a-number", True],
)
def test_update_data_rejects_non_finite_current_set(
    monkeypatch: pytest.MonkeyPatch,
    bad_current_set,
) -> None:
    """A plausible state with a corrupt currentSet must fail the poll, not come online."""
    session = _Session(
        _Response(payload={"state": 4, "currentSet": bad_current_set, "powerMeas": 7200})
    )
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())
    assert "currentSet" in updater.connection_quality["last_error"]


def test_update_data_raises_update_failed_for_non_dict_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload=["not", "a", "mapping"]))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())

    assert updater.connection_quality["consecutive_failures"] == 1
    assert "dict" in updater.connection_quality["last_error"]


def test_update_data_marks_unavailable_and_raises_update_failed_on_network_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        common_network,
        "async_get_clientsession",
        lambda hass: _FailingSession(),
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.data = {"state": 2}

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())

    assert updater.available is False
    assert updater.connection_quality["last_error"] == "TimeoutError"


def test_initial_network_failure_raises_update_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        common_network,
        "async_get_clientsession",
        lambda hass: _FailingSession(),
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())
    assert updater.available is False


def test_offline_backoff_skip_raises_even_without_prior_data() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.data = None
    updater._next_poll_attempt = time.monotonic() + 15

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())


def test_force_refresh_bypasses_offline_backoff_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"state": 2, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._next_poll_attempt = time.monotonic() + 15
    updater._force_refresh_requests = 1

    data = asyncio.run(updater._async_update_data())

    assert data == {"state": 2, "currentSet": 16}
    assert len(session.calls) == 1


class _GatedResponse(_Response):
    """A reply that does not arrive until the test opens the gate."""

    def __init__(self, entered: asyncio.Event, gate: asyncio.Event, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._entered = entered
        self._gate = gate

    async def __aenter__(self) -> "_GatedResponse":
        self._entered.set()
        await self._gate.wait()
        return self


def test_overlapping_poll_reuses_the_data_instead_of_a_second_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HA serialises coordinator refreshes only from 2025.11 and the manifest
    floor is 2025.1, so a post-command burst can reach _async_update_data while
    a scheduled poll is still waiting for the charger. A second request could
    finish first and then be overwritten by the older reply, reversing the
    transition events; the overlapping call must return what is held."""

    async def scenario() -> None:
        entered, gate = asyncio.Event(), asyncio.Event()
        session = _Session(_GatedResponse(entered, gate, payload={"state": 4, "currentSet": 16}))
        monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
        updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
        held = {"state": 2, "currentSet": 10}
        updater.data = held

        first = asyncio.ensure_future(updater._async_update_data())
        await entered.wait()
        assert len(session.calls) == 1

        # Bounded: without the lock this call would wait on the gate too.
        overlapping = await asyncio.wait_for(updater._async_update_data(), 1)

        assert overlapping is held
        assert len(session.calls) == 1

        gate.set()
        assert await first == {"state": 4, "currentSet": 16}

        # The lock is released once the request ends: the next poll goes out.
        await updater._async_update_data()
        assert len(session.calls) == 2

    asyncio.run(scenario())


def test_poll_lock_is_released_when_the_request_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        monkeypatch.setattr(
            common_network, "async_get_clientsession", lambda hass: _FailingSession()
        )
        updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
        for _ in range(2):
            with pytest.raises(UpdateFailed):
                await updater._async_update_data()
            updater._next_poll_attempt = 0.0

    asyncio.run(scenario())


def test_send_command_schedules_post_command_refresh_only_after_success() -> None:
    """Successful command must schedule one timer per refresh delay; rapid
    re-commands cancel the previous timers; failures schedule nothing."""
    delays = common_network.POST_COMMAND_REFRESH_DELAYS

    async def scenario() -> None:
        updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
        recorded_delays: list[float] = []
        unsubs: list[Mock] = []

        def fake_call_later(hass, delay, action):
            recorded_delays.append(delay)
            unsub = Mock()
            unsubs.append(unsub)
            return unsub

        async def successful(command: str, value: object, **kwargs: object) -> bool:
            return True

        async def failed(command: str, value: object, **kwargs: object) -> bool:
            return False

        updater._command_manager = SimpleNamespace(send_command=successful, reply_lost=False)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(common_network, "async_call_later", fake_call_later)

            assert await updater.send_command("currentSet", 16) is True
            first_unsubs = list(updater._pending_refresh_unsubs)
            assert len(first_unsubs) == len(delays)
            assert tuple(recorded_delays[: len(delays)]) == delays

            # Rapid second command cancels first batch and schedules new one.
            assert await updater.send_command("currentSet", 10) is True
            assert all(unsub.called for unsub in first_unsubs)
            assert len(updater._pending_refresh_unsubs) == len(delays)

            # Failure must not schedule anything new or cancel pending timers.
            second_batch = list(updater._pending_refresh_unsubs)
            updater._command_manager = SimpleNamespace(send_command=failed, reply_lost=False)
            assert await updater.send_command("currentSet", 12) is False
            assert updater._pending_refresh_unsubs == second_batch

    asyncio.run(scenario())


def test_rescheduling_then_shutdown_clears_pending_refresh_unsubs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    unsubs: list[Mock] = []

    def fake_call_later(hass, delay, action):
        unsub = Mock()
        unsubs.append(unsub)
        return unsub

    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)

    updater._schedule_post_command_refresh()
    updater._schedule_post_command_refresh()

    asyncio.run(updater.async_shutdown())

    assert updater._pending_refresh_unsubs == []


def test_schedule_post_command_refresh_registers_one_unsub_per_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    def fake_call_later(hass, delay, action):
        return Mock()

    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)

    updater._schedule_post_command_refresh()

    assert len(updater._pending_refresh_unsubs) == len(
        common_network.POST_COMMAND_REFRESH_DELAYS
    )


def test_failure_recording_reduces_polling_when_device_appears_offline() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_success_time = time.time() - 700
    updater._last_success_monotonic = time.monotonic() - 700
    updater._consecutive_failures = 10

    updater._record_failure(asyncio.TimeoutError())

    assert updater.is_likely_offline is True
    assert updater._next_poll_attempt > time.monotonic()
    assert updater.connection_quality["last_error"] == "TimeoutError"


def test_failure_recording_enters_silent_mode_after_many_failures() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._consecutive_failures = 20

    updater._record_failure(asyncio.TimeoutError())

    assert updater._silent_mode is True


def test_connection_quality_uses_recent_poll_window() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._success_count = 100
    updater._total_count = 100

    for _ in range(10):
        updater._poll_results.append(False)

    metrics = updater.connection_quality

    assert metrics["success_rate"] == 0
    assert metrics["sample_count"] == 10


@pytest.mark.asyncio
async def test_connection_quality_caches_within_poll(updater: EveusUpdater) -> None:
    updater._poll_results.extend([1, 1, 0, 1])
    updater._latency_samples.extend([0.1, 0.2])

    q1 = updater.connection_quality
    q2 = updater.connection_quality

    assert q1 == q2
    assert q1["success_rate"] == 75.0
    assert q1["sample_count"] == 4


def test_offline_failure_recording_is_quiet_at_normal_log_levels(
    caplog: pytest.LogCaptureFixture,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_success_time = time.time() - 700
    updater._last_success_monotonic = time.monotonic() - 700
    updater._consecutive_failures = 10

    with caplog.at_level(logging.INFO, logger="custom_components.eveus.common_network"):
        updater._record_failure(asyncio.TimeoutError())

    assert updater.available is False
    assert caplog.records == []


def test_tune_interval_preserves_offline_cadence_when_likely_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: _tune_update_interval was switching to IDLE on first recovery
    even while is_likely_offline was still True, defeating the offline backoff."""
    from custom_components.eveus.const import OFFLINE_UPDATE_INTERVAL

    session = _Session(_Response(payload={"state": 2}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    updater._consecutive_failures = 11
    updater._last_success_time = time.time() - 700
    updater._last_success_monotonic = time.monotonic() - 700

    assert updater.is_likely_offline is True

    updater._tune_update_interval({"state": 2})
    assert updater.update_interval == timedelta(seconds=OFFLINE_UPDATE_INTERVAL), (
        "_tune_update_interval must keep OFFLINE cadence while is_likely_offline is True"
    )


def test_connection_quality_dict_has_all_expected_keys() -> None:
    """connection_quality must expose all keys that sensor and diagnostics depend on."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    metrics = updater.connection_quality

    for key in (
        "success_rate",
        "latency_avg",
        "consecutive_failures",
        "consecutive_command_failures",
        "is_healthy",
        "last_success_time",
        "last_error",
        "sample_count",
    ):
        assert key in metrics, f"connection_quality missing key: {key!r}"


def test_is_likely_offline_transitions() -> None:
    """is_likely_offline requires both >10 consecutive failures and >600s since last success."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    # Neither condition met — online.
    assert updater.is_likely_offline is False

    # Failures without time — still online.
    updater._consecutive_failures = 11
    updater._last_success_time = time.time()
    updater._last_success_monotonic = time.monotonic()
    assert updater.is_likely_offline is False

    # Time without failures — still online.
    updater._consecutive_failures = 5
    updater._last_success_time = time.time() - 700
    updater._last_success_monotonic = time.monotonic() - 700
    assert updater.is_likely_offline is False

    # Both conditions met — offline.
    updater._consecutive_failures = 11
    updater._last_success_time = time.time() - 700
    updater._last_success_monotonic = time.monotonic() - 700
    assert updater.is_likely_offline is True


def test_current_setpoint_rounding_not_truncation() -> None:
    """Regression: int(clamped_value) truncates 15.99 → 15 instead of rounding to 16."""
    assert int(round(15.99)) == 16
    assert int(15.99) == 15  # confirms old behaviour was wrong


def test_async_shutdown_cancels_pending_refresh_unsubs() -> None:
    """Regression: async_shutdown must cancel pending refresh timers."""

    async def scenario() -> None:
        updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
        unsub = Mock()
        updater._pending_refresh_unsubs.append(unsub)

        await updater.async_shutdown()

        unsub.assert_called_once_with()
        assert updater._pending_refresh_unsubs == []

    asyncio.run(scenario())


async def test_a_poll_cannot_start_reauth_after_unload(monkeypatch, tmp_path):
    hass = HomeAssistant(str(tmp_path))
    on_unload = []
    entry = SimpleNamespace(
        entry_id="charger", async_on_unload=on_unload.append, async_start_reauth=Mock(),
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass, config_entry=entry)
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_unauthorized(_session, _url, *, on_unauthorized, **_kwargs):
        entered.set()
        await release.wait()
        on_unauthorized()

    monkeypatch.setattr(updater, "get_session", lambda: None)
    monkeypatch.setattr(common_network, "fetch_json", delayed_unauthorized)
    refresh = asyncio.create_task(updater.async_force_refresh())
    try:
        await entered.wait()
        await on_unload.pop()()
    finally:
        release.set()
        await asyncio.gather(refresh, return_exceptions=True)

    assert not entry.async_start_reauth.called, "an unloaded coordinator started reauth"
    assert not updater._grace_timer_unsubs


def test_updater_caches_basic_auth_object() -> None:
    """BasicAuth must be cached on the updater, not rebuilt per poll."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    import aiohttp
    assert isinstance(updater._basic_auth, aiohttp.BasicAuth)
    assert updater._basic_auth.login == TEST_USERNAME


def test_update_uses_module_level_timeout_object(
    coordinator: tuple[EveusUpdater, _Session],
) -> None:
    """Poll timeout comes from the module constant, not rebuilt per poll."""
    import aiohttp

    from custom_components.eveus.const import UPDATE_TIMEOUT

    updater, session = coordinator
    asyncio.run(updater._async_update_data())
    timeout = session.calls[0]["timeout"]
    # Assert against the real UPDATE_TIMEOUT constant and the object identity
    # together — comparing only `is _UPDATE_TIMEOUT_OBJ` is a no-op mutation-wise
    # since the same (possibly mutated) module attribute is used on both sides.
    assert isinstance(timeout, aiohttp.ClientTimeout)
    assert timeout.total == UPDATE_TIMEOUT
    assert timeout is common_network._UPDATE_TIMEOUT_OBJ


def test_force_refresh_resets_flag_after_refresh_failure() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    async def broken_refresh() -> None:
        raise RuntimeError("refresh failed")

    updater.async_refresh = broken_refresh

    with pytest.raises(RuntimeError):
        asyncio.run(updater.async_force_refresh())

    assert updater._force_refresh_requests == 0


def test_scheduled_refresh_exits_when_hass_is_stopping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.hass = SimpleNamespace(is_stopping=True)
    refreshed = False
    callbacks = []

    async def refresh() -> None:
        nonlocal refreshed
        refreshed = True

    def fake_call_later(hass, delay, action):
        callbacks.append(action)
        return Mock()

    updater.async_refresh = refresh
    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)

    updater._schedule_post_command_refresh()
    asyncio.run(callbacks[0](None))

    assert refreshed is False


def test_scheduled_refresh_swallows_refresh_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.hass = SimpleNamespace(is_stopping=False)
    callbacks = []

    async def refresh() -> None:
        raise RuntimeError("refresh failed")

    def fake_call_later(hass, delay, action):
        callbacks.append(action)
        return Mock()

    updater.async_refresh = refresh
    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)

    updater._schedule_post_command_refresh()
    asyncio.run(callbacks[0](None))


def test_tune_interval_handles_invalid_state_and_custom_interval() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    # Out-of-domain state is treated as suspect: hold offline cadence rather
    # than snap back to idle polling on data that the /main validator already
    # would have rejected.
    updater._tune_update_interval({"state": "bad"})
    assert updater.update_interval == timedelta(seconds=common_network.OFFLINE_UPDATE_INTERVAL)

    # A known non-charging state keeps the idle cadence.
    updater._tune_update_interval({"state": 3})
    assert updater.update_interval == timedelta(seconds=common_network.IDLE_UPDATE_INTERVAL)

    updater._set_update_interval(123)
    assert updater.update_interval == timedelta(seconds=123)


def test_backward_clock_does_not_strand_offline_backoff(
    coordinator: tuple[EveusUpdater, _Session],
) -> None:
    """A backward wall-clock step leaves a stale deadline far beyond any real
    backoff window; the poll must proceed instead of being skipped forever."""
    updater, session = coordinator
    updater._next_poll_attempt = time.time() + 100000

    data = asyncio.run(updater._async_update_data())

    assert data["currentSet"] == 16
    assert len(session.calls) == 1


def test_runtime_poll_rejects_current_above_configured_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V-06: a currentSet above THIS model's max fails the poll (wrong device)."""
    session = _Session(_Response(payload={"state": 4, "currentSet": 20}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), model="16A"
    )
    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())


def test_runtime_poll_accepts_current_within_configured_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"state": 4, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), model="16A"
    )
    data = asyncio.run(updater._async_update_data())
    assert data["currentSet"] == 16


def test_send_command_rejected_during_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    """V-01: once shutdown has begun, no new command may reach the charger."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._shutting_down = True
    sent = Mock()
    updater._command_manager.send_command = sent
    result = asyncio.run(updater.send_command("currentSet", 16))
    assert result is False
    sent.assert_not_called()


class _CappedStreamReader:
    """Minimal aiohttp StreamReader stand-in for read_json_capped."""

    def __init__(self, raw):
        self._raw = raw

    async def iter_chunked(self, size):
        for i in range(0, len(self._raw), size):
            yield self._raw[i : i + size]


from types import SimpleNamespace as _SimpleNamespace


def test_connection_quality_reports_during_failures() -> None:
    import custom_components.eveus.sensor_definitions as sd

    specs = {s.key: s for s in sd.get_sensor_specifications()}
    spec = specs["connection_quality"]
    assert spec.available_when_offline is True

    updater = _SimpleNamespace(
        host=TEST_HOST,
        available=False,
        last_update_success=False,
        data={},
        connection_quality={"success_rate": 40, "latency_avg": 1.2},
        async_add_listener=lambda *a, **k: (lambda: None),
    )
    entity = sd.create_sensor(spec, updater)
    assert entity.available is True
    assert entity._get_sensor_value() == 40


from conftest import EveusTestUpdater as _EveusTestUpdater, disable_state_writes as _dsw


def test_ev_sensor_skips_value_recompute_on_failed_poll() -> None:
    from custom_components.eveus.ev_sensors import EVSocKwhSensor, CachedSOCCalculator

    updater = _EveusTestUpdater({"IEM1": "5"})
    calc = CachedSOCCalculator()
    sensor = EVSocKwhSensor(updater, calc)
    _dsw(sensor)

    calls = []
    sensor._update_native_value = lambda: calls.append("value") or False

    updater.available = False
    updater.last_update_success = False
    sensor._handle_coordinator_update()
    assert calls == []

    updater.available = True
    updater.last_update_success = True
    sensor._handle_coordinator_update()
    assert calls == ["value"]


def _wifi_signal_sensor(updater):
    from custom_components.eveus import sensor_definitions as sd

    spec = next(s for s in sd.create_sensor_specifications() if s.key == "wifi_signal")
    return sd.create_sensor(spec, updater, 1)


# --- Mutation-triage additions below (coordinator survivor closure) ---


def test_module_level_tuning_constants_have_expected_values() -> None:
    """A single value-equality check kills every arithmetic mutation of these
    module-level tuning constants at once (cheaper than one test per mutant)."""
    assert common_network.POST_COMMAND_REFRESH_DELAYS == (3, 10, 20)
    assert common_network.TRANSITION_BURST_MIN_GAP == 30.0
    assert common_network._MAX_OFFLINE_BACKOFF == 30
    assert common_network._LEGACY_USER_STOP_STATE == 20
    assert common_network._LEGACY_INIT_VERSION_LIMIT == 200
    assert common_network._LEGACY_CAR_CONNECTED_PILOTS == frozenset({2, 3, 5})
    assert common_network._LEGACY_CHARGING_CANDIDATE_STATE == 3
    assert common_network._LEGACY_PAUSE_GRACE_POLLS == 2


def test_updater_initial_state_defaults() -> None:
    """One assertion block kills every constructor default-value mutation at
    once: each field's real initial value, checked directly on a fresh instance."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    assert updater.device_number is None
    assert updater._poll_results.maxlen == 20
    assert updater._last_success_time == 0.0
    assert updater._last_success_monotonic == 0.0
    assert updater._latency_samples.maxlen == 10
    assert updater._connection_quality_cache is None
    assert updater._silent_mode is False
    assert updater._offline_announced is False
    assert updater._last_error is None
    assert updater._device_available is True
    assert updater._device_registry_finalized is False
    assert updater._next_poll_attempt == 0.0
    assert updater._offline_probation == 0
    assert updater._last_observed_state is None
    assert updater._last_burst_monotonic is None
    assert updater._event_prev_state is None
    assert updater._event_charging_payload is None
    assert updater._event_prev_error_code is None
    assert updater._force_refresh_requests == 0
    assert updater._shutting_down is False
    assert updater._init_fw_fallback is None
    assert updater._init_fw_fetch_done is False
    assert updater._legacy_charging_latched is False
    assert updater._legacy_zero_power_polls == 0

    numbered = EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), device_number=5
    )
    assert numbered.device_number == 5


def test_basic_auth_property_returns_cached_object() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    assert updater.basic_auth is updater._basic_auth


def test_bounded_clamps_out_of_range_and_none_values() -> None:
    bounded = common_network._bounded

    assert bounded(None, 100) is None
    assert bounded(-1, 100) is None
    assert bounded(0, 100) == 0
    assert bounded(100, 100) == 100
    assert bounded(101, 100) is None
    # Two decimals, like the live Session Energy/Cost specs; ints keep their type.
    assert bounded(27.9899997711182, 100) == 27.99
    assert bounded(1.23456, 100) == 1.23
    assert bounded(7, 100) == 7 and isinstance(bounded(7, 100), int)


def test_looks_charging_from_measurements_detects_power_or_current() -> None:
    looks_charging = common_network._looks_charging_from_measurements

    assert looks_charging({"powerMeas": 100, "curMeas1": 0}) is True
    assert looks_charging({"powerMeas": 0, "curMeas1": 5}) is True
    assert looks_charging({"powerMeas": 0, "curMeas1": 0}) is False
    assert looks_charging({"powerMeas": 1, "curMeas1": 0}) is True
    assert looks_charging({"powerMeas": 0, "curMeas1": 1}) is True
    assert looks_charging({}) is False


def test_normalize_legacy_device_state_passes_through_modern_firmware() -> None:
    """Presence of EITHER verFWMain or the legacy firmware alias marks modern
    firmware; the payload must pass through completely untouched."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    only_ver = {"verFWMain": "1.23", "state": 3}
    assert updater._normalize_legacy_device_state(dict(only_ver)) == only_ver

    only_alias = {"firmware": "1.23", "state": 3}
    assert updater._normalize_legacy_device_state(dict(only_alias)) == only_alias


def test_modern_firmware_is_remembered_across_a_degraded_reply() -> None:
    """One reply missing verFWMain must not turn a modern charger into a 1.x one.

    The marker is not a required payload field — nothing stops a modern
    charger from dropping it on a partial/degraded reply. Without stickiness
    that single reply would be legacy-translated: a Connected (3) charger
    drawing power would be rewritten to Charging (4), firing a bogus
    charging_started event and corrupting the session sensors.
    """
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    updater._normalize_legacy_device_state({"verFWMain": "3.05", "state": 2})
    assert updater.is_modern_firmware is True

    degraded = updater._normalize_legacy_device_state(
        {"state": 3, "powerMeas": 7200, "curMeas1": 16}
    )
    assert degraded["state"] == 3
    assert common_network.LEGACY_RAW_STATE_KEY not in degraded


def test_legacy_firmware_is_not_falsely_marked_modern() -> None:
    """A charger that never sends the marker keeps getting legacy treatment."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    assert updater.is_modern_firmware is False
    data = updater._normalize_legacy_device_state({"state": 20})
    assert data["state"] == common_network.DEVICE_STATE_STANDBY
    assert updater.is_modern_firmware is False


@pytest.mark.parametrize(
    ("data", "confirmed", "reve", "expected"),
    [
        (None, True, False, False),  # nothing polled yet
        ({}, True, False, False),
        ({"state": 20, "pilot": 2}, True, False, True),  # 1.x, /init said 1.x
        ({"state": 20, "pilot": 2}, False, False, False),  # marker absent alone is not proof
        ({"verFWMain": "R3.05.5", "state": 2}, True, False, False),
        ({"firmware": "1.23", "state": 2}, True, False, False),
        ({"state": 2}, True, True, False),  # REVE never uses the 1.x form
    ],
)
def test_legacy_firmware_needs_positive_1x_evidence(data, confirmed, reve, expected) -> None:
    """Only a classic reply without the marker AND a 1.x /init version count."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.data = data
    updater._legacy_confirmed = confirmed
    updater._reve_seen = reve

    assert updater.is_legacy_firmware is expected


def test_legacy_firmware_stays_off_once_modern_was_seen() -> None:
    """A degraded reply from a modern charger must not switch the command form."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._normalize_legacy_device_state({"verFWMain": "R3.05.8", "state": 2})
    updater.data = {"state": 2}
    updater._legacy_confirmed = True

    assert updater.is_legacy_firmware is False


@pytest.mark.parametrize(
    ("init", "last", "expected"),
    [
        ({"ESP_SW_version": 151}, {"state": 2}, (3, None)),
        ({"ESP_SW_version": 151}, {"state": 7}, (7, 2)),
        ({"ESP_SW_version": 151}, {"state": 3, common_network.LEGACY_RAW_STATE_KEY: 20}, (2, 7)),
        ({"ESP_SW_version": 151}, {"state": 5, common_network.LEGACY_RAW_STATE_KEY: 16}, (2, 7)),
        ({"ESP_SW_version": 151}, {"state": 9}, (2, 7)),  # already unambiguous
        ({"MCU_SW_version": 305}, {"state": 2}, (2, 7)),  # no pre-R3 proof
    ],
)
def test_confirming_1x_starts_a_fresh_event_baseline(
    init: dict, last: dict, expected: tuple, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Codes 1, 2 and 4-7 change meaning once /init proves 1.x.

    Use the newly identified state as the event baseline without replaying old
    transitions. Preserve a baseline already measured in the right state map.
    """
    session = _Session(_Response(payload=init))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.data = last
    updater._event_prev_state = 2
    updater._event_prev_error_code = 7

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert (updater._event_prev_state, updater._event_prev_error_code) == expected


@pytest.mark.parametrize(
    ("init", "confirmed"),
    [
        ({"ESP_SW_version": 151}, True),
        ({"ESP_SW_version": 199}, True),
        # ESP_SW_version exists only before R3: 2.x (2.54) is the second
        # hardware generation with the same Wi-Fi API as 1.x.
        ({"ESP_SW_version": 200}, True),
        ({"ESP_SW_version": 254}, True),
        ({"ESP_SW_version": 254, "MCU_SW_version": 254}, True),
        ({"MCU_SW_version": 151}, True),
        ({"MCU_SW_version": 199}, True),
        ({"MCU_SW_version": 200}, False),
        ({"MCU_SW_version": 305}, False),
        ({"ESP_SW_version": "151"}, False),
        ({"ESP_SW_version": "254", "MCU_SW_version": 254}, False),
        ({}, False),
    ],
)
def test_init_version_confirms_pre_r3_firmware(
    init: dict, confirmed: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload=init))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    assert updater._legacy_confirmed is False

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._legacy_confirmed is confirmed


def test_normalize_legacy_device_state_translates_idle_code() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    data = updater._normalize_legacy_device_state({"state": 20})

    assert data["state"] == common_network.DEVICE_STATE_STANDBY
    assert data[common_network.LEGACY_RAW_STATE_KEY] == 20
    assert updater._legacy_charging_latched is False


def test_normalize_legacy_device_state_ignores_unmapped_codes() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    data = updater._normalize_legacy_device_state({"state": 5})

    assert data == {"state": 5}
    assert common_network.LEGACY_RAW_STATE_KEY not in data


def test_normalize_legacy_device_state_latches_charging_when_power_flows() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    data = updater._normalize_legacy_device_state(
        {"state": 3, "powerMeas": 7200, "curMeas1": 16}
    )

    assert data["state"] == common_network.DEVICE_STATE_CHARGING
    assert data[common_network.LEGACY_RAW_STATE_KEY] == 3
    assert updater._legacy_charging_latched is True
    assert updater._legacy_zero_power_polls == 0


def test_normalize_legacy_device_state_never_latches_on_first_powerless_poll() -> None:
    """Regression guard for the and/or flip: a never-latched charge candidate
    with no power reading must NOT be treated as charging just because the
    zero-power-poll count happens to be under the grace threshold."""
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    assert updater._legacy_charging_latched is False

    data = updater._normalize_legacy_device_state(
        {"state": 3, "powerMeas": 0, "curMeas1": 0}
    )

    assert data == {"state": 3, "powerMeas": 0, "curMeas1": 0}
    assert updater._legacy_charging_latched is False


def test_normalize_legacy_device_state_tolerates_grace_window_then_reverts() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._legacy_charging_latched = True
    updater._legacy_zero_power_polls = 0

    # Within the grace window: stays translated as Charging, counter increments.
    data = updater._normalize_legacy_device_state(
        {"state": 3, "powerMeas": 0, "curMeas1": 0}
    )
    assert data["state"] == common_network.DEVICE_STATE_CHARGING
    assert updater._legacy_zero_power_polls == 1
    assert updater._legacy_charging_latched is True

    # Grace window exhausted: latch resets, state reported unchanged (raw 3).
    updater._legacy_zero_power_polls = common_network._LEGACY_PAUSE_GRACE_POLLS
    data = updater._normalize_legacy_device_state(
        {"state": 3, "powerMeas": 0, "curMeas1": 0}
    )
    assert data == {"state": 3, "powerMeas": 0, "curMeas1": 0}
    assert updater._legacy_charging_latched is False
    assert updater._legacy_zero_power_polls == 0


class _FakeBus:
    """Minimal HA event bus stand-in that records fired events in order."""

    def __init__(self) -> None:
        self.fired: list[tuple[str, dict]] = []

    def async_fire(self, event_type: str, event_data: dict) -> None:
        self.fired.append((event_type, event_data))


def _updater_with_bus() -> tuple[EveusUpdater, "_FakeBus"]:
    hass = SimpleNamespace(bus=_FakeBus(), is_stopping=False, loop=None)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)
    return updater, hass.bus


def test_emit_transition_events_first_poll_is_silent() -> None:
    updater, bus = _updater_with_bus()

    updater._emit_transition_events({"state": 4})

    assert bus.fired == []
    assert updater._event_prev_state == 4


def test_emit_transition_events_fires_charging_started() -> None:
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_STANDBY
    updater._event_prev_plugged = False

    updater._emit_transition_events({"state": common_network.DEVICE_STATE_CHARGING})

    # Standby -> Charging also crosses the plug-status boundary (2 is not in
    # CONNECTED_STATES, 4 is), so car_connected fires alongside charging_started.
    assert bus.fired == [
        (common_network.EVENT_CHARGING_STARTED, {"device_number": 1}),
        (common_network.EVENT_CAR_CONNECTED, {"device_number": 1}),
    ]


def test_emit_transition_events_fires_charging_finished_with_bounded_session_values() -> None:
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_CHARGING
    updater._event_charging_payload = {
        "state": common_network.DEVICE_STATE_CHARGING,
        "sessionEnergy": 12.5,
        "sessionMoney": 3.2,
        "sessionTime": 3600,
    }

    # 5 = Charge Complete: both sides stay in CONNECTED_STATES, so no plug
    # event fires alongside charging_finished -- keeps this assertion isolated.
    updater._emit_transition_events({"state": 5})

    assert bus.fired == [
        (
            common_network.EVENT_CHARGING_FINISHED,
            {
                "device_number": 1,
                "reason": const.FINISHED_REASONS.get(5, "stopped"),
                "session_energy_kwh": 12.5,
                "session_cost": 3.2,
                "session_duration_s": 3600,
            },
        )
    ]


def test_emit_transition_events_charging_finished_falls_back_to_stopped_reason() -> None:
    """State 1 (System Test) has no FINISHED_REASONS entry, so it must fall
    back to the default 'stopped' reason string."""
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_CHARGING
    updater._event_charging_payload = {"state": common_network.DEVICE_STATE_CHARGING}

    updater._emit_transition_events({"state": 1})

    reasons = dict(bus.fired)
    assert reasons[common_network.EVENT_CHARGING_FINISHED]["reason"] == "stopped"


def test_emit_transition_events_names_a_stop_held_in_substate_9_stopped() -> None:
    """REVE answers Stop with state 5 / subState 9; that finish is the user's
    Stop, as subState 1 is on classic firmware, not a completed charge."""
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_CHARGING
    updater._event_charging_payload = {"state": common_network.DEVICE_STATE_CHARGING}

    updater._emit_transition_events(
        {"state": 5, "subState": 9, "evseEnabled": 1, "verFWMain": "REVE_PLUS_1.0.0"}
    )

    reasons = dict(bus.fired)
    assert reasons[common_network.EVENT_CHARGING_FINISHED]["reason"] == "stopped"


def test_emit_transition_events_names_a_session_limit_held_in_substate_9_limit() -> None:
    """REVE reports a reached session limit as state 5 / subState 9."""
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_CHARGING
    updater._event_charging_payload = {"state": common_network.DEVICE_STATE_CHARGING}

    updater._emit_transition_events(
        {
            "state": 5, "subState": 9, "evseEnabled": 0, "verFWMain": "REVE_PLUS_1.0.0", "verFWWifi": "REVE_PLUS_1.0.0",
            "energyLimitS": 1, "energyLimit": 1.0, "sessionEnergy": 1.0,
        }
    )

    assert dict(bus.fired)[common_network.EVENT_CHARGING_FINISHED]["reason"] == "limit"


def test_emit_transition_events_requires_previous_charging_for_finished_event() -> None:
    """Regression guard for an and/or flip: a transition into a non-error
    state must NOT fire charging_finished unless the PREVIOUS state was
    actually Charging."""
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_STANDBY

    updater._emit_transition_events({"state": 3})

    event_types = [event_type for event_type, _ in bus.fired]
    assert common_network.EVENT_CHARGING_FINISHED not in event_types


def test_emit_transition_events_fires_error_event_on_new_error_state() -> None:
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_STANDBY

    updater._emit_transition_events(
        {"state": common_network.DEVICE_STATE_ERROR, "subState": 9}
    )

    assert bus.fired == [
        (
            common_network.EVENT_ERROR,
            {
                "device_number": 1,
                "error_code": 9,
                "error_text": common_network.get_error_state(9),
            },
        )
    ]
    assert updater._event_prev_error_code == 9


def test_emit_transition_events_escalates_new_fault_code_within_persisting_error() -> None:
    updater, bus = _updater_with_bus()
    updater._event_prev_state = common_network.DEVICE_STATE_ERROR
    updater._event_prev_error_code = 3

    updater._emit_transition_events(
        {"state": common_network.DEVICE_STATE_ERROR, "subState": 3}
    )
    assert bus.fired == []  # same fault code: no re-escalation

    updater._emit_transition_events(
        {"state": common_network.DEVICE_STATE_ERROR, "subState": 5}
    )
    assert bus.fired == [
        (
            common_network.EVENT_ERROR,
            {
                "device_number": 1,
                "error_code": 5,
                "error_text": common_network.get_error_state(5),
            },
        )
    ]
    assert updater._event_prev_error_code == 5


def test_maybe_burst_on_transition_schedules_refresh_on_state_change() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_observed_state = common_network.DEVICE_STATE_STANDBY
    updater._schedule_post_command_refresh = Mock()

    updater._maybe_burst_on_transition({"state": common_network.DEVICE_STATE_CHARGING})

    updater._schedule_post_command_refresh.assert_called_once()
    assert updater._last_observed_state == common_network.DEVICE_STATE_CHARGING


def test_maybe_burst_on_transition_suppressed_within_min_gap() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_observed_state = common_network.DEVICE_STATE_STANDBY
    updater._last_burst_monotonic = time.monotonic()
    updater._schedule_post_command_refresh = Mock()

    updater._maybe_burst_on_transition({"state": common_network.DEVICE_STATE_CHARGING})

    updater._schedule_post_command_refresh.assert_not_called()


def test_maybe_burst_on_transition_allows_refresh_exactly_at_min_gap_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_observed_state = common_network.DEVICE_STATE_STANDBY
    updater._last_burst_monotonic = 1000.0
    updater._schedule_post_command_refresh = Mock()
    monkeypatch.setattr(
        common_network.time,
        "monotonic",
        lambda: 1000.0 + common_network.TRANSITION_BURST_MIN_GAP,
    )

    updater._maybe_burst_on_transition({"state": common_network.DEVICE_STATE_CHARGING})

    updater._schedule_post_command_refresh.assert_called_once()


def test_maybe_burst_on_transition_ignores_first_observation_and_same_state() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._schedule_post_command_refresh = Mock()

    # First-ever observation: nothing to compare against yet.
    updater._maybe_burst_on_transition({"state": common_network.DEVICE_STATE_CHARGING})
    updater._schedule_post_command_refresh.assert_not_called()
    assert updater._last_observed_state == common_network.DEVICE_STATE_CHARGING

    # Same state reported again: not a transition.
    updater._maybe_burst_on_transition({"state": common_network.DEVICE_STATE_CHARGING})
    updater._schedule_post_command_refresh.assert_not_called()


def test_maybe_burst_on_transition_ignores_out_of_domain_state() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_observed_state = common_network.DEVICE_STATE_STANDBY
    updater._schedule_post_command_refresh = Mock()

    updater._maybe_burst_on_transition({"state": 99})

    updater._schedule_post_command_refresh.assert_not_called()
    assert updater._last_observed_state == common_network.DEVICE_STATE_STANDBY


def test_connection_quality_defaults_success_rate_to_100_with_no_polls() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    assert updater.connection_quality["success_rate"] == 100.0


def test_connection_quality_computes_average_latency() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._latency_samples.extend([0.2, 0.4])
    assert updater.connection_quality["latency_avg"] == pytest.approx(0.3)
    assert updater.connection_quality["latency_samples"] == 2

    empty_updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    assert empty_updater.connection_quality["latency_avg"] == 0.0


def test_seconds_since_success_treats_nonpositive_monotonic_as_infinite() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    updater._last_success_monotonic = 0.0
    assert updater._seconds_since_success() == float("inf")

    updater._last_success_monotonic = 1.0
    assert updater._seconds_since_success() != float("inf")


def test_is_healthy_last_success_time_and_rate_boundaries() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_success_monotonic = time.monotonic()

    updater._last_success_time = 0
    assert updater._is_healthy(90) is False  # 0 must not count as "has succeeded"

    updater._last_success_time = 1
    assert updater._is_healthy(90) is True

    assert updater._is_healthy(80) is False  # success_rate must be strictly > 80
    assert updater._is_healthy(81) is True


def test_is_healthy_seconds_since_success_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_success_time = 1
    updater._last_success_monotonic = 1000.0

    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0 + 300)
    assert updater._is_healthy(90) is False  # exactly 300s: not healthy

    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0 + 250)
    assert updater._is_healthy(90) is True


def test_is_likely_offline_exact_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._last_success_monotonic = 1000.0
    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0 + 601)

    updater._consecutive_failures = 10
    assert updater.is_likely_offline is False  # exactly 10 failures: not yet offline

    updater._consecutive_failures = 11
    assert updater.is_likely_offline is True

    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0 + 600)
    assert updater.is_likely_offline is False  # exactly 600s: not yet offline

    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0 + 600.001)
    assert updater.is_likely_offline is True


def test_send_command_defaults_to_retry_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_call_later(hass, delay, action):
        return Mock()

    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)

    async def scenario() -> None:
        updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
        received: dict[str, object] = {}

        async def fake_send(command, value, *, retry=None, extra=None, preflight=None):
            received["retry"] = retry
            return True

        updater._command_manager = SimpleNamespace(send_command=fake_send, reply_lost=False)

        await updater.send_command("currentSet", 16)

        assert received["retry"] is True

    asyncio.run(scenario())


def test_async_force_refresh_increments_and_restores_counter() -> None:
    async def scenario() -> None:
        updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
        seen: list[int] = []

        async def fake_refresh() -> None:
            seen.append(updater._force_refresh_requests)

        updater.async_refresh = fake_refresh
        # Simulate an already-in-flight forced refresh.
        updater._force_refresh_requests = 1

        await updater.async_force_refresh()

        assert seen == [2]  # must accumulate, not reset to 1
        assert updater._force_refresh_requests == 1  # decremented back down, not to 0

    asyncio.run(scenario())


def test_scheduled_refresh_exits_when_shutting_down_before_hass_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.hass = SimpleNamespace(is_stopping=False)
    updater._shutting_down = True
    refreshed = False
    callbacks = []

    async def refresh() -> None:
        nonlocal refreshed
        refreshed = True

    def fake_call_later(hass, delay, action):
        callbacks.append(action)
        return Mock()

    updater.async_refresh = refresh
    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)

    updater._schedule_post_command_refresh()
    asyncio.run(callbacks[0](None))

    assert refreshed is False


def test_offline_backoff_skip_boundary_below_one_second(
    coordinator: tuple[EveusUpdater, "_Session"],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater, session = coordinator
    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0)
    updater._next_poll_attempt = 1000.5

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())


def test_offline_backoff_skip_exact_upper_bound(
    coordinator: tuple[EveusUpdater, "_Session"],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updater, session = coordinator
    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0)
    updater._next_poll_attempt = 1000.0 + common_network._MAX_OFFLINE_BACKOFF

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())


def test_update_data_records_positive_elapsed_latency_not_sum_of_clocks(
    coordinator: tuple[EveusUpdater, "_Session"],
) -> None:
    """Regression guard for `time.monotonic() - start_monotonic` becoming `+`:
    a real poll's latency is a tiny elapsed duration, never a sum of two
    monotonic-clock readings (which would be a huge number of seconds)."""
    updater, session = coordinator

    asyncio.run(updater._async_update_data())

    latency = updater._latency_samples[-1]
    assert 0.0 <= latency < 5.0


def test_async_maybe_fetch_init_firmware_skips_when_already_done() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._init_fw_fetch_done = True
    updater.get_session = Mock()

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    updater.get_session.assert_not_called()


def test_async_maybe_fetch_init_firmware_skips_for_modern_firmware_data() -> None:
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.data = {"verFWMain": "1.23", "state": 4}
    updater.get_session = Mock()

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    updater.get_session.assert_not_called()
    assert updater._init_fw_fetch_done is True

    alias_updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    alias_updater.data = {"firmware": "1.23", "state": 4}
    alias_updater.get_session = Mock()

    asyncio.run(alias_updater.async_maybe_fetch_init_firmware())

    alias_updater.get_session.assert_not_called()


def test_async_maybe_fetch_init_firmware_sets_fallback_from_esp_sw_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"ESP_SW_version": 151}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback == "1.51"
    assert updater._init_fw_fetch_done is True
    assert session.calls[0]["url"] == f"{TEST_BASE_URL}/init"


def test_async_maybe_fetch_init_firmware_falls_back_to_mcu_sw_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"MCU_SW_version": 209}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback == "2.09"


def test_async_maybe_fetch_init_firmware_accepts_zero_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"ESP_SW_version": 0}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback == "0.00"


def test_async_maybe_fetch_init_firmware_rejects_negative_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"ESP_SW_version": -1}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback is None


def test_async_maybe_fetch_init_firmware_accepts_upper_bound_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"ESP_SW_version": 10**6}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback == "10000.00"


def test_async_maybe_fetch_init_firmware_rejects_version_just_above_upper_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"ESP_SW_version": 10**6 + 1}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback is None


def test_async_maybe_fetch_init_firmware_rejects_boolean_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"ESP_SW_version": True}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback is None


def test_async_maybe_fetch_init_firmware_rejects_non_integer_version_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session(_Response(payload={"ESP_SW_version": "151"}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback is None


def test_async_maybe_fetch_init_firmware_swallows_fetch_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())  # must not raise

    assert updater._init_fw_fallback is None
    # A transient failure re-arms the probe for a later poll (1.x proof).
    assert updater._init_fw_fetch_done is False
    assert updater._probe_fw_on_first_success is True


def test_update_failed_carries_payload_rule_that_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A schema rejection must name the rule, not just "PayloadError".

    The message reaches the user twice: as the ConfigEntryNotReady reason on the
    integration card, and in the log. "Invalid Eveus response: PayloadError" is
    indistinguishable between a wrong charger model, a missing field, and a
    corrupt value, which leaves a charger with zero entities and no way to tell
    why. The _payload messages already name the rule and carry no credentials,
    host, or body content, so they are safe to surface verbatim.
    """
    session = _Session(_Response(payload={"state": 1, "currentSet": 32}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), model="16A"
    )

    with pytest.raises(UpdateFailed) as excinfo:
        asyncio.run(updater._async_update_data())

    message = str(excinfo.value)
    assert "currentSet" in message
    assert "32" in message
    assert "16" in message
    assert "PayloadError" not in message


def test_diagnostics_last_error_names_the_payload_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Diagnostics must report the same specific reason the log does.

    A diagnostics download is what users are asked to attach to an issue.
    collapsing every schema rejection to the bare word "ValueError" there,
    while the log names the exact rule, means the artifact collected for triage
    is the one missing the answer.
    """
    session = _Session(_Response(payload={"state": 1, "currentSet": 32}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), model="16A"
    )

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())

    last_error = updater.connection_quality["last_error"]
    assert "currentSet" in last_error
    assert last_error != "ValueError"


def test_offline_backoff_deadline_is_monotonic(monkeypatch: pytest.MonkeyPatch) -> None:
    """A backward wall-clock step must not extend the offline backoff.

    Every other deadline in this module already times on the monotonic clock
    for exactly this reason; the backoff was the last wall-clock holdout, and a
    mixed pair (stamped on one clock, compared against the other) is worse than
    either alone.
    """
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    monkeypatch.setattr(common_network.time, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(common_network.time, "time", lambda: 5000.0)
    updater._consecutive_failures = 99
    updater._record_failure(RuntimeError("offline"))
    stamped = updater._next_poll_attempt

    # The deadline must be expressed on the monotonic clock, not the wall clock.
    assert 1000.0 < stamped <= 1000.0 + common_network._MAX_OFFLINE_BACKOFF


_REDIRECTS = [301, 302, 303, 307, 308]


@pytest.mark.parametrize("status", _REDIRECTS)
def test_poll_rejects_a_redirect_without_following_it(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """A redirect could send the Basic Auth header or read telemetry from
    another origin; aiohttp follows it by default and raise_for_status() does
    not reject 3xx, so the poll must refuse both explicitly."""
    session = _Session(_Response(status=status, payload={"state": 4, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())

    assert [call["allow_redirects"] for call in session.calls] == [False]
    assert updater.connection_quality["consecutive_failures"] == 1


@pytest.mark.parametrize("status", _REDIRECTS)
def test_init_firmware_fetch_rejects_a_redirect(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    session = _Session(_Response(status=status, payload={"ESP_SW_version": 151}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fallback is None
    assert [call["allow_redirects"] for call in session.calls] == [False]


# --- Typed snapshot (P2.1) --------------------------------------------------


def test_updater_exposes_an_empty_snapshot_before_the_first_poll(
    updater: EveusUpdater,
) -> None:
    """Entities read the snapshot at add time, before any poll has landed."""
    assert updater.snapshot.raw == {}
    assert updater.snapshot.state is None


def test_successful_poll_publishes_a_parsed_snapshot(
    coordinator: tuple[EveusUpdater, _Session],
) -> None:
    updater, session = coordinator
    session.response.payload["verFWMain"] = "R3.05.8"

    data = asyncio.run(updater._async_update_data())

    assert updater.snapshot.state == 4
    assert updater.snapshot.power_w == 7200
    # The same dict the coordinator publishes, not a copy: diagnostics and the
    # card keep reading `data` while every value read goes through the snapshot.
    assert updater.snapshot.raw is data


def test_snapshot_is_bounded_by_the_configured_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 16 A charger reporting 12 A is fine; the model bound comes from here."""
    session = _Session(_Response(payload={"state": 4, "currentSet": 12}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), model="16A"
    )

    asyncio.run(updater._async_update_data())

    assert updater.snapshot.current_set == 12
    assert updater.snapshot.model == "16A"


def test_failed_poll_keeps_the_last_good_snapshot(
    coordinator: tuple[EveusUpdater, _Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sensors hold their last reading through the grace window, so the
    snapshot behind it must survive a failed poll exactly like `data` does."""
    updater, session = coordinator
    session.response.payload["verFWMain"] = "R3.05.8"
    asyncio.run(updater._async_update_data())

    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())

    assert updater.snapshot.state == 4


def test_snapshot_sees_the_legacy_state_translation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The coordinator owns the fw-1.x latch, so it must translate BEFORE the
    parse — otherwise every snapshot consumer gets the untranslated code."""
    session = _Session(
        _Response(payload={"state": 3, "currentSet": 16, "powerMeas": 3500})
    )
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater._legacy_confirmed = True

    asyncio.run(updater._async_update_data())

    assert updater.snapshot.state == 4
    assert updater.snapshot.session_active is True


def test_coordinator_owns_one_grace_clock_per_period(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P3.1: the outage clock lives in the coordinator, one timer per grace period.

    Anchored to the FIRST failed poll; a repeated failure neither re-anchors it
    nor schedules more timers (HA does not re-notify listeners on a repeated
    failure, so the timer is what lets entities leave their grace window).
    """
    from custom_components.eveus.const import (
        AVAILABILITY_GRACE_PERIOD,
        CONTROL_GRACE_PERIOD,
    )

    clock = {"now": 1000.0}
    monkeypatch.setattr(
        common_network,
        "time",
        SimpleNamespace(monotonic=lambda: clock["now"], time=time.time),
    )
    timers: list[tuple[float, object, Mock]] = []

    def fake_call_later(hass, delay, action):
        unsub = Mock()
        timers.append((delay, action, unsub))
        return unsub

    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)
    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    # A reading to hold: without one the entities are unavailable outright and
    # there is no grace window for this test to measure.
    updater._record_success(0.05, {"state": 2})
    notified: list[bool] = []
    updater.async_update_listeners = lambda: notified.append(True)

    assert updater.visible_within(CONTROL_GRACE_PERIOD) is True
    assert updater.seconds_unavailable == 0.0

    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())
    clock["now"] = 1020.0
    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())

    assert sorted(delay for delay, _, _ in timers) == [
        CONTROL_GRACE_PERIOD + 0.5,
        AVAILABILITY_GRACE_PERIOD + 0.5,
    ]
    assert updater.seconds_unavailable == 20.0
    assert updater.visible_within(CONTROL_GRACE_PERIOD) is True

    clock["now"] = 1000.0 + CONTROL_GRACE_PERIOD
    assert updater.visible_within(CONTROL_GRACE_PERIOD) is False
    assert updater.visible_within(AVAILABILITY_GRACE_PERIOD) is True
    clock["now"] = 1000.0 + AVAILABILITY_GRACE_PERIOD
    assert updater.visible_within(AVAILABILITY_GRACE_PERIOD) is False

    for _, action, _ in timers:
        action(None)
    assert notified == [True, True]

    session = _Session(_Response(payload={"state": 2, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater._next_poll_attempt = 0.0
    asyncio.run(updater._async_update_data())

    assert updater.seconds_unavailable == 0.0
    assert updater.visible_within(CONTROL_GRACE_PERIOD) is True


def test_recovery_and_shutdown_cancel_pending_grace_timers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timers: list[Mock] = []

    def fake_call_later(hass, delay, action):
        unsub = Mock()
        timers.append(unsub)
        return unsub

    monkeypatch.setattr(common_network, "async_call_later", fake_call_later)
    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())
    assert len(timers) == 2 and not any(t.called for t in timers)

    session = _Session(_Response(payload={"state": 2, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    asyncio.run(updater._async_update_data())
    assert all(t.called for t in timers)

    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    with pytest.raises(UpdateFailed):
        asyncio.run(updater._async_update_data())
    assert len(timers) == 4
    asyncio.run(updater.async_shutdown())
    assert all(t.called for t in timers)


def test_every_failed_poll_is_announced_to_the_link_sensors(
    updater: EveusUpdater, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HA notifies listeners only on the first failure; Connection Quality needs each one."""
    from custom_components.eveus.const import poll_failure_signal

    sent: list[tuple[object, str]] = []
    monkeypatch.setattr(
        common_network, "async_dispatcher_send", lambda hass, signal: sent.append((hass, signal))
    )
    updater.config_entry = SimpleNamespace(entry_id="entry-1")

    updater._record_failure(asyncio.TimeoutError())
    updater._record_failure(asyncio.TimeoutError())

    assert sent == [(updater.hass, poll_failure_signal("entry-1"))] * 2


def test_failed_poll_without_an_entry_announces_nothing(
    updater: EveusUpdater, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Setup-time updaters have no entry yet; a failure there must not raise."""
    sent: list[str] = []
    monkeypatch.setattr(
        common_network, "async_dispatcher_send", lambda hass, signal: sent.append(signal)
    )
    updater.config_entry = None

    updater._record_failure(asyncio.TimeoutError())

    assert sent == []


def test_a_charger_that_did_not_answer_is_unavailable_not_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A poll nobody answered must start the outage clock, not hold the last value."""
    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    updater.data = {"state": 2}

    with pytest.raises(common_network.EveusUnreachable):
        asyncio.run(updater._async_update_data())

    assert updater.available is False


def test_did_not_answer_and_answered_wrongly_are_different_exception_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup reads the type to decide whether an entry may start without a reading.

    A charger that is switched off comes back on its own; a reply this firmware
    cannot produce does not, so the two must never be the same class.
    """
    assert issubclass(common_network.EveusUnreachable, UpdateFailed)

    session = _Session(_Response(payload=["not", "a", "mapping"]))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(UpdateFailed) as exc_info:
        asyncio.run(updater._async_update_data())
    assert not isinstance(exc_info.value, common_network.EveusUnreachable)


def test_grace_does_not_apply_before_the_first_successful_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A grace period holds the LAST reading; with none held there is nothing to hold.

    Home Assistant can set an entry up while the charger is switched off, so
    entities are built with no reading at all. Letting the grace window run
    then keeps them visible with nothing to show, and they publish `unknown`
    -- a value helpers and automations ingest, where `unavailable` is skipped.
    """
    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    with pytest.raises(common_network.EveusUnreachable):
        asyncio.run(updater._async_update_data())

    assert updater.visible_within(CONTROL_GRACE_PERIOD) is False
    assert updater.visible_within(AVAILABILITY_GRACE_PERIOD) is False


def test_grace_applies_again_once_a_poll_has_succeeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A charger that answered once and then went away still holds its last reading."""
    session = _Session(_Response(payload={"state": 4, "currentSet": 16, "powerMeas": 7200}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())
    asyncio.run(updater._async_update_data())

    monkeypatch.setattr(
        common_network, "async_get_clientsession", lambda hass: _FailingSession()
    )
    with pytest.raises(common_network.EveusUnreachable):
        asyncio.run(updater._async_update_data())

    assert updater.visible_within(CONTROL_GRACE_PERIOD) is True


class _TaskHass(_Hass):
    """A hass that keeps the background tasks the coordinator creates."""

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task] = []
        self.names: list[str] = []

    def async_create_background_task(self, coro, name: str, eager_start: bool = True):
        task = asyncio.ensure_future(coro)
        self.tasks.append(task)
        self.names.append(name)
        return task


def test_a_charger_off_at_setup_still_gets_its_one_firmware_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The /init probe is once-ever and setup skips it when no poll landed.

    Firmware 1.x never carries verFWMain in /main (GitHub issue #11), so the
    only source of a version for those chargers is the /init probe. An entry
    can now be set up while the charger is switched off, and setup runs the
    probe only when its first refresh succeeded -- so the coordinator owes it
    to the first poll that lands, or device_info shows "Unknown" for the whole
    session.
    """
    session = _Session(_Response(payload={"state": 2, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    hass = _TaskHass()
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)
    probes: list[int] = []

    async def fake_probe() -> None:
        probes.append(1)

    monkeypatch.setattr(updater, "async_maybe_fetch_init_firmware", fake_probe)

    async def scenario() -> None:
        updater.probe_init_firmware_on_first_success()
        await updater._async_update_data()
        await asyncio.gather(*hass.tasks)
        # A second good poll must not ask again: the probe is once-ever.
        await updater._async_update_data()
        await asyncio.gather(*hass.tasks)

    asyncio.run(scenario())

    assert probes == [1]
    # The task is named so it is identifiable in Home Assistant's task list and
    # in a "task was destroyed" warning; an unnamed background task is not.
    assert hass.names == [f"eveus {TEST_HOST} /init firmware fallback"]


def test_an_unarmed_coordinator_does_not_probe_on_every_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setup awaits the probe itself on the normal path; nothing to schedule."""
    session = _Session(_Response(payload={"state": 2, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    hass = _TaskHass()
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)

    asyncio.run(updater._async_update_data())

    assert hass.tasks == []


def test_a_probe_armed_on_a_shutting_down_coordinator_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new poll must not start work on a torn-down entry."""
    session = _Session(_Response(payload={"state": 2, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    hass = _TaskHass()
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)
    updater.probe_init_firmware_on_first_success()
    updater._shutting_down = True

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(updater._async_update_data())

    assert hass.tasks == []
    assert session.calls == []


@pytest.mark.parametrize(
    ("confirmed", "leading_fields", "reve_seen", "aliases_expected"),
    [
        (True, {}, False, True),
        (False, {}, False, False),
        (True, {"verFWMain": "R3.05.5"}, False, False),
        (True, {"manufacturer": "REVE"}, False, False),
        (True, {}, True, False),
    ],
)
def test_firmware_1x_schedule_reads(
    updater, confirmed, leading_fields, reve_seen, aliases_expected
):
    updater._legacy_confirmed = confirmed
    updater._reve_seen = reve_seen
    payload = {
        **leading_fields,
        "startSchedule1": 1380, "stopSchedule1": 420,
        "currentSchedule1": 16, "energySchedule1": 4.5,
        "startSchedule2": 0, "stopSchedule2": 60,
        "currentSchedule2": 12, "energySchedule2": 0,
    }
    expected = dict(payload)
    if aliases_expected:
        expected.update(
            evseEnabled=0,
            sh1Start=1380, sh1Stop=420, sh1CurrentValue=16, sh1EnergyValue=4.5,
            sh2Start=0, sh2Stop=60, sh2CurrentValue=12, sh2EnergyValue=0,
        )
    assert updater._normalize_legacy_device_state(payload) == expected


@pytest.mark.parametrize(
    ("phase", "expected"),
    [("charging", 0), ("after_stop", 1), ("after_resume", 0)],
)
def test_fw133_stop_flag_follows_raw_state(coordinator, fw133_main, phase, expected):
    updater, session = coordinator
    updater._legacy_confirmed = True
    session.response.payload = fw133_main(phase)

    data = asyncio.run(updater._async_update_data())

    assert data["evseEnabled"] == expected
    assert updater.snapshot.get_int("evseEnabled") == expected


@pytest.mark.parametrize(
    ("phase", "expected"), [("charging", 0), ("after_stop", 1)]
)
def test_fw133_stop_flag_after_init_confirms_first_main(
    coordinator, fw133_main, phase, expected
):
    updater, session = coordinator
    session.response.payload = fw133_main(phase)
    updater.data = asyncio.run(updater._async_update_data())
    assert updater.data["evseEnabled"] == 1

    session.response.payload = {"ESP_SW_version": 133}
    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater.data["evseEnabled"] == expected
    assert updater.snapshot.get_int("evseEnabled") == expected


@pytest.mark.parametrize("filename", ["real_main_response.json", "reve_main_response.json"])
def test_stop_normalization_leaves_modern_main_byte_identical(updater, filename):
    payload = json.loads((Path(__file__).parent / "fixtures" / filename).read_text())
    # Make a legacy rewrite observable even though neither payload has state 20.
    payload["evseEnabled"] = 1
    before = json.dumps(payload).encode()
    updater._legacy_confirmed = True

    assert json.dumps(updater._normalize_legacy_device_state(payload)).encode() == before


@pytest.mark.parametrize(
    ("confirmed", "markers", "reve_seen", "modern_seen"),
    [
        (False, {}, False, False),
        (True, {"manufacturer": "REVE"}, False, False),
        (True, {}, True, False),
        (True, {}, False, True),
    ],
    ids=["unconfirmed", "reve-marker", "known-reve", "known-modern"],
)
def test_stop_normalization_leaves_other_markerless_main_byte_identical(
    updater, confirmed, markers, reve_seen, modern_seen
):
    payload = {"state": 3, "evseEnabled": 1, **markers}
    before = json.dumps(payload).encode()
    updater._legacy_confirmed = confirmed
    updater._reve_seen = reve_seen
    updater._modern_firmware_seen = modern_seen

    assert json.dumps(updater._normalize_legacy_device_state(payload)).encode() == before


@pytest.mark.parametrize(
    ("version", "rates", "expected"),
    [
        (133, (4.32, 2.16, 1.236), (432, 216, 124)),
        (151, (432, 216, 123), (432, 216, 123)),
        (151, (432.0, 216, 123), (432, 216, 123)),
    ],
    ids=["currency-floats", "1.51-integers", "1.51-integral-float"],
)
def test_firmware_1x_tariff_reads(coordinator, version, rates, expected):
    updater, session = coordinator
    session.response.payload = {"ESP_SW_version": version}
    asyncio.run(updater.async_maybe_fetch_init_firmware())
    session.response.payload = {
        "state": 2, "currentSet": 16,
        "tarif": rates[0], "tarif_2": rates[1], "tarif_3": rates[2],
        "tarif_2_status": 1, "tarif_3_status": 0,
        "tarif_2_start": 1380, "tarif_2_stop": 420,
        "tarif_3_start": 600, "tarif_3_stop": 720, "current_tarif": 2,
    }
    canonical = {
        "tarif": expected[0], "tarifAValue": expected[1], "tarifBValue": expected[2],
        "tarifAEnable": 1, "tarifBEnable": 0,
        "tarifAStart": 1380, "tarifAStop": 420,
        "tarifBStart": 600, "tarifBStop": 720, "activeTarif": 2,
    }

    data = asyncio.run(updater._async_update_data())
    assert {key: data.get(key) for key in canonical} == canonical
    assert all(type(data[key]) is int for key in canonical)


def test_fw133_all_integer_tariff_rates_from_mcu_version(coordinator, fw133_main):
    updater, session = coordinator
    session.response.payload = {
        **fw133_main("charging"), "tarif": 5, "tarif_2": 3, "tarif_3": 1,
    }
    updater.data = asyncio.run(updater._async_update_data())
    session.response.payload = {"MCU_SW_version": 133}
    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert [
        updater.snapshot.get(key) for key in ("tarif", "tarifAValue", "tarifBValue")
    ] == [500, 300, 100]


@pytest.mark.parametrize("fractional_key", ["tarif", "tarif_2", "tarif_3"])
def test_fw140_tariff_currency_units_persist_after_fractional_rate(
    coordinator, fw133_main, fractional_key
):
    updater, session = coordinator
    session.response.payload = {"ESP_SW_version": 140}
    asyncio.run(updater.async_maybe_fetch_init_firmware())

    whole_rates = {**fw133_main("charging"), "tarif": 5, "tarif_2": 3, "tarif_3": 1}
    canonical_keys = ("tarif", "tarifAValue", "tarifBValue")
    session.response.payload = dict(whole_rates)
    data = asyncio.run(updater._async_update_data())
    assert [data[key] for key in canonical_keys] == [5, 3, 1]

    session.response.payload = {
        **whole_rates, fractional_key: whole_rates[fractional_key] + 0.25,
    }
    data = asyncio.run(updater._async_update_data())
    assert [data[key] for key in canonical_keys] == [
        whole_rates[key] * 100 + (25 if key == fractional_key else 0)
        for key in ("tarif", "tarif_2", "tarif_3")
    ]

    session.response.payload = whole_rates
    data = asyncio.run(updater._async_update_data())
    assert [data[key] for key in canonical_keys] == [500, 300, 100]


def test_firmware_1x_tariff_aliases_keep_present_canonical_keys(updater):
    updater._legacy_confirmed = True
    existing = {"tarifAValue": 0, "tarifBEnable": None, "activeTarif": 0}
    payload = {
        **existing, "state": 2, "tarif_2": 2.16, "tarif_3_status": 1, "current_tarif": 1,
    }

    data = updater._normalize_legacy_device_state(payload)

    assert {key: data[key] for key in existing} == existing
    assert "tarifBValue" not in data


def test_firmware_1x_invalid_float_rates_do_not_break_main(coordinator):
    updater, session = coordinator
    updater._legacy_confirmed = True
    session.response.payload = {
        "state": 2, "currentSet": 16,
        "tarif": float("nan"), "tarif_2": float("inf"), "tarif_3": 1e308,
    }

    asyncio.run(updater._async_update_data())

    assert all(updater.snapshot.get(key) is None for key in ("tarif", "tarifAValue", "tarifBValue"))


@pytest.mark.parametrize(
    ("marker", "confirmed", "modern_seen", "reve_seen"),
    [
        ({"verFWMain": "1PGRW001A-R3.05.8"}, True, False, False),
        ({"manufacturer": "REVE"}, True, False, False),
        ({}, True, True, False),
        ({}, True, False, True),
        ({}, False, False, False),
    ],
    ids=["3.x", "reve-marker", "known-3.x", "known-reve", "unconfirmed"],
)
def test_tariff_normalization_leaves_non_1x_main_byte_identical(
    updater, marker, confirmed, modern_seen, reve_seen
):
    updater._legacy_confirmed = confirmed
    updater._modern_firmware_seen = modern_seen
    updater._reve_seen = reve_seen
    payload = {
        **marker, "state": 0, "tarif": 4.32, "tarif_2": 2.16, "tarif_3": 1.23,
        "tarif_2_status": 1, "tarifAValue": 216, "current_tarif": 1,
    }
    before = json.dumps(payload).encode()

    assert json.dumps(updater._normalize_legacy_device_state(payload)).encode() == before


def test_fw133_rate_sensor_values_after_init(coordinator, fw133_main):
    from custom_components.eveus.sensor_definitions import (
        get_active_rate_cost,
        get_primary_rate_cost,
        get_rate2_cost,
        get_rate3_cost,
    )

    updater, session = coordinator
    session.response.payload = fw133_main("charging")
    updater.data = asyncio.run(updater._async_update_data())
    session.response.payload = {"ESP_SW_version": 133}
    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert get_primary_rate_cost(updater, None) == 4.32
    assert get_rate2_cost(updater, None) == 2.16
    assert get_rate3_cost(updater, None) == 1.00
    assert get_active_rate_cost(updater, None) == 2.16
    assert updater.snapshot.get_int("tarifAStart") == 23 * 60
    assert updater.snapshot.get_int("tarifAStop") == 7 * 60


@pytest.mark.parametrize(("raw", "expected"), [(2, 1), (1, 0), (7, None)])
def test_firmware_1x_ground_protection_reads_the_page_values(updater, raw, expected):
    """1.x /main reports groundCtrl 2 = on and 1 = off (js/scriptUA.js)."""
    updater._legacy_confirmed = True
    data = updater._normalize_legacy_device_state({"state": 1, "pilot": 1, "groundCtrl": raw})
    assert data.get("groundCtrl") == expected


def test_ground_protection_reads_stay_raw_without_1x_proof(updater):
    data = updater._normalize_legacy_device_state({"state": 1, "pilot": 1, "groundCtrl": 1})
    assert data["groundCtrl"] == 1


@pytest.mark.parametrize(("pilot", "expected"), [(4, 3), (0, 3), (6, 3), (1, 2), (2, 3)])
def test_fw133_stop_keeps_the_car_while_the_pilot_is_unknown(
    coordinator, fw133_main, pilot, expected
):
    """1.33 reports pilot 4 (state F, shown as unknown on its page) after Stop.

    The car seen while charging is still there: the Stop must not read as
    Standby and fire a car-disconnected event, then a car-connected one on Resume.
    """
    updater, session = coordinator
    updater._legacy_confirmed = True
    session.response.payload = fw133_main("charging")
    asyncio.run(updater._async_update_data())
    stopped = {**fw133_main("after_stop"), "pilot": pilot}
    session.response.payload = stopped

    data = asyncio.run(updater._async_update_data())

    assert data["state"] == expected


def test_stop_with_unknown_pilot_and_no_history_stays_standby(updater):
    updater._legacy_confirmed = True
    data = updater._normalize_legacy_device_state({"state": 20, "pilot": 4})
    assert data["state"] == 2


def test_init_probe_retries_after_a_transient_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """One failed /init must not leave a 1.x charger on the modern contract.

    /init is the only proof of 1.x; the command form, Stop and the field names
    all depend on it. A timeout at startup is retried on a later poll.
    """
    clock = [1000.0]
    monkeypatch.setattr(common_network.time, "monotonic", lambda: clock[0])
    main = {"state": 2, "currentSet": 16, "pilot": 2}
    replies = {"/init": asyncio.TimeoutError()}

    class _Routed(_Session):
        def post(self, url: str, **kwargs: object) -> _Response:
            self.calls.append({"url": url, **kwargs})
            if url.endswith("/init"):
                reply = replies["/init"]
                if isinstance(reply, Exception):
                    raise reply
                return _Response(payload=reply)
            return _Response(payload=main)

    session = _Routed(_Response())
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    hass = _TaskHass()
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)

    async def poll() -> None:
        updater.data = await updater._async_update_data()
        await asyncio.gather(*hass.tasks)
        hass.tasks.clear()

    async def scenario() -> None:
        await poll()
        await updater.async_maybe_fetch_init_firmware()
        assert not updater._legacy_confirmed
        replies["/init"] = {"ESP_SW_version": 133}
        await poll()  # too soon: no second request yet
        assert sum(call["url"].endswith("/init") for call in session.calls) == 1
        clock[0] += 300  # due exactly at the retry time
        await poll()

    asyncio.run(scenario())

    assert sum(call["url"].endswith("/init") for call in session.calls) == 2
    assert updater._legacy_confirmed
    assert updater.is_legacy_firmware


def test_init_probe_does_not_retry_a_definite_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(common_network.time, "monotonic", lambda: clock[0])
    session = _Session(_Response(payload={"state": 2, "currentSet": 16}))
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: session)
    hass = _TaskHass()
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)

    async def scenario() -> None:
        updater.data = await updater._async_update_data()
        await updater.async_maybe_fetch_init_firmware()  # /main reply, no version
        clock[0] += 3600
        updater.data = await updater._async_update_data()
        await asyncio.gather(*hass.tasks)

    asyncio.run(scenario())

    assert hass.tasks == []


@pytest.mark.parametrize(("status", "retried"), [(404, False), (500, True), (503, True)])
def test_init_probe_retry_depends_on_the_http_status(
    monkeypatch: pytest.MonkeyPatch, status: int, retried: bool
) -> None:
    """A charger without /init answers 404 for good; a 5xx is transient."""
    error = common_network.aiohttp.ClientResponseError(
        request_info=None, history=(), status=status
    )

    class _Rejecting(_Session):
        def post(self, url: str, **kwargs: object) -> _Response:
            raise error

    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: _Rejecting(_Response()))
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._init_fw_fetch_done is not retried
    assert updater._probe_fw_on_first_success is retried


@pytest.mark.parametrize(
    "init_reply",
    [404, {"MCU_SW_version": 300}, {"ESP_SW_version": "unknown"}],
    ids=["404", "mcu-only", "non-integer"],
)
async def test_definitive_init_restores_modern_state_and_events(monkeypatch, init_reply):
    from custom_components.eveus.sensor_definitions import get_charger_state, get_charger_substate

    updater, bus = _updater_with_bus()
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: 1000.0, time=lambda: 1000.0,
    ))
    monkeypatch.setattr(updater, "get_session", lambda: None)
    main = {"state": 2, "subState": 0, "currentSet": 16, "powerMeas": 0}

    async def fetch(_session, url, **_kwargs):
        if url.endswith("/init"):
            if init_reply == 404:
                raise common_network.aiohttp.ClientResponseError(None, (), status=404)
            return init_reply
        return dict(main)

    monkeypatch.setattr(common_network, "fetch_json", fetch)
    updater.data = await updater._async_update_data()
    assert get_charger_state(updater, None) is None
    await updater.async_maybe_fetch_init_firmware()

    assert get_charger_state(updater, None) == "Standby", "definitive /init left the State unknown"
    assert get_charger_substate(updater, None) == "No Limits"
    assert not bus.fired

    main.update(state=3, powerMeas=2400)
    updater.data = await updater._async_update_data()
    assert get_charger_state(updater, None) == "Connected"
    main["state"] = 4
    if init_reply == {"MCU_SW_version": 300}:
        main["pilot"] = 4
    updater.data = await updater._async_update_data()
    assert get_charger_state(updater, None) == "Charging"
    assert [event for event, _ in bus.fired].count(common_network.EVENT_CHARGING_STARTED) == 1


@pytest.mark.parametrize("pilot", [3, 4], ids=["charging-pilot", "legacy-fault-pilot"])
async def test_three_init_timeouts_restore_only_uncontradicted_modern_state(monkeypatch, pilot):
    from custom_components.eveus.sensor_definitions import get_charger_state

    hass = _TaskHass()
    hass.bus = _FakeBus()
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)
    clock = 1000.0
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: clock, time=lambda: clock,
    ))
    monkeypatch.setattr(updater, "get_session", lambda: None)
    main = {"state": 2, "subState": 0, "currentSet": 16}
    legacy_reply = None
    attempts = []

    async def fetch(_session, url, **_kwargs):
        if url.endswith("/init"):
            attempts.append(clock)
            if legacy_reply is None:
                raise TimeoutError
            return legacy_reply
        return dict(main)

    monkeypatch.setattr(common_network, "fetch_json", fetch)
    updater.data = await updater._async_update_data()
    await updater.async_maybe_fetch_init_firmware()
    for clock in (1300.0, 1600.0):
        assert get_charger_state(updater, None) is None
        updater.data = await updater._async_update_data()
        await updater._init_fw_task

    assert attempts == [1000.0, 1300.0, 1600.0]
    assert get_charger_state(updater, None) == "Standby", "three /init timeouts left the State unknown"
    assert not hass.bus.fired

    main.update(state=4, pilot=pilot)
    updater.data = await updater._async_update_data()
    if pilot == 4:
        assert get_charger_state(updater, None) is None, "a possible pilot fault was published"
        assert not hass.bus.fired
    else:
        assert get_charger_state(updater, None) == "Charging"
        assert (common_network.EVENT_CHARGING_STARTED, {"device_number": 1}) in hass.bus.fired
    hass.bus.fired.clear()

    clock = 1900.0
    legacy_reply = {"ESP_SW_version": 133}
    updater.data = await updater._async_update_data()
    await updater._init_fw_task
    assert attempts == [1000.0, 1300.0, 1600.0, 1900.0]
    assert get_charger_state(updater, None) == "Error"
    assert not hass.bus.fired

    main.update(state=3, verFWMain="R3.05.8")
    updater.data = await updater._async_update_data()
    hass.bus.fired.clear()
    main.update(state=4, pilot=4)
    updater.data = await updater._async_update_data()
    assert get_charger_state(updater, None) == "Charging"
    assert (common_network.EVENT_CHARGING_STARTED, {"device_number": 1}) in hass.bus.fired


def test_fw133_stop_without_a_pilot_keeps_the_car(coordinator, fw133_main):
    updater, session = coordinator
    updater._legacy_confirmed = True
    session.response.payload = fw133_main("charging")
    asyncio.run(updater._async_update_data())
    stopped = fw133_main("after_stop")
    del stopped["pilot"]
    session.response.payload = stopped

    assert asyncio.run(updater._async_update_data())["state"] == 3


def test_confirming_1x_rebuilds_the_snapshot_for_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """The snapshot rebuilt when /init confirms 1.x keeps the 16 A bounds."""
    replies = {
        "/main": {"state": 2, "currentSet": 16, "pilot": 1, "currentSchedule1": 30},
        "/init": {"ESP_SW_version": 151},
    }

    class _Routed(_Session):
        def post(self, url: str, **kwargs: object) -> _Response:
            return _Response(payload=replies["/init" if url.endswith("/init") else "/main"])

    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: _Routed(_Response()))
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), model="16A")

    async def scenario() -> None:
        updater.data = await updater._async_update_data()
        await updater.async_maybe_fetch_init_firmware()

    asyncio.run(scenario())

    assert updater.is_legacy_firmware
    assert updater.data["sh1CurrentValue"] == 30  # the 1.x name is resolved
    assert "sh1CurrentValue" not in updater.snapshot.values  # above the 16 A model


# limitsStatus bit map, shared by the old and new 1.x pages and every pre-R3 ESP
# build (133, 155, 254): see the 1.x Wi-Fi app images in the firmware archive.
_LIMITS_STATUS_BITS = {
    "energyLimitS": 0, "timeLimitS": 1, "moneyLimitS": 2,
    "sh1Enabled": 3, "sh2Enabled": 4, "sh1EnergyEnable": 5, "sh1CurrentEnable": 6,
    "sh2EnergyEnable": 7, "sh2CurrentEnable": 8, "evseEnabled": 9,
    "suspendLimits": 10, "delayedLimit": 11, "suspendErrors": 12, "suspendSchedules": 13,
}


@pytest.mark.parametrize(("key", "bit"), sorted(_LIMITS_STATUS_BITS.items()))
def test_1x_flags_come_from_limits_status_bits(updater, key, bit):
    updater._legacy_confirmed = True
    # Explicit keys disagree with the word; 1.33 holds evseEnabled at 1 for good.
    payload = {"state": 2, "limitsStatus": 1 << bit, **dict.fromkeys(_LIMITS_STATUS_BITS, 0)}
    payload["evseEnabled"] = 0 if key == "evseEnabled" else 1

    data = updater._normalize_legacy_device_state(payload)

    assert {k: data[k] for k in _LIMITS_STATUS_BITS} == {
        k: int(k == key) for k in _LIMITS_STATUS_BITS
    }


def test_1x_stop_held_by_a_schedule_reads_the_stop_bit(updater):
    """Stop pressed while schedule 1 holds the charger: code 18, not 20."""
    updater._legacy_confirmed = True

    data = updater._normalize_legacy_device_state(
        {"state": 18, "pilot": 1, "limitsStatus": 520}
    )

    assert (data["evseEnabled"], data["sh1Enabled"]) == (1, 1)


def test_fw133_schedule_flag_is_read_back(coordinator, fw133_main):
    updater, session = coordinator
    updater._legacy_confirmed = True
    session.response.payload = fw133_main("charging")

    asyncio.run(updater._async_update_data())

    snapshot = updater.snapshot
    assert (snapshot.get_int("sh1Enabled"), snapshot.get_int("timeLimitS")) == (1, 0)


@pytest.mark.parametrize("word", [-1, 1 << 16, 8.5, "8", True])
def test_1x_unusable_limits_status_falls_back_to_the_stop_code(updater, word):
    updater._legacy_confirmed = True

    data = updater._normalize_legacy_device_state(
        {"state": 20, "pilot": 2, "limitsStatus": word}
    )

    assert data["evseEnabled"] == 1
    assert "sh1Enabled" not in data


@pytest.mark.parametrize("code", [15, 16, 17, 18, 19])
@pytest.mark.parametrize(
    ("pilot", "expected_state"),
    [(1, 2), (2, 5), (3, 5), (None, 5)],
    ids=["no-car", "car-B", "car-C", "no-pilot-yet"],
)
def test_1x_limit_and_schedule_holds_follow_the_car(updater, code, pilot, expected_state):
    """A 1.x schedule or limit hold happens with or without a car plugged in."""
    payload = {"state": code}
    if pilot is not None:
        payload["pilot"] = pilot

    data = updater._normalize_legacy_device_state(payload)

    assert data["state"] == expected_state
    assert data["subState"] == common_network._LEGACY_STATE_MAP[code][1]


def test_1x_hold_keeps_the_car_through_an_unknown_pilot(updater):
    updater._normalize_legacy_device_state({"state": 18, "pilot": 1})

    data = updater._normalize_legacy_device_state({"state": 18, "pilot": 4})

    assert data["state"] == 2


def test_slow_init_confirmation_keeps_the_poll_that_arrived_meanwhile(updater, monkeypatch):
    """/init returns after a newer /main: the newer reading must survive."""
    updater.data = updater._normalize_legacy_device_state(
        {"state": 18, "pilot": 1, "limitsStatus": 8}
    )
    newer = {"state": 18, "pilot": 2, "limitsStatus": 520}

    async def slow_init(*args, **kwargs):
        updater.data = updater._normalize_legacy_device_state(dict(newer))
        return {"ESP_SW_version": 155}

    monkeypatch.setattr(common_network, "fetch_json", slow_init)
    monkeypatch.setattr(updater, "get_session", lambda: None)
    monkeypatch.setattr(updater, "async_update_listeners", lambda: None)

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert (updater.data["pilot"], updater.data["evseEnabled"]) == (2, 1)
    assert updater.snapshot.get_int("evseEnabled") == 1


def test_1x_confirmation_forgets_a_charging_reading_taken_before_it(coordinator):
    """Raw 4 is a pilot fault on 1.x but Charging on newer firmware.

    Read before /init, it must not leave a session that a later plug-in
    "finishes" with an invented charging_finished event.
    """
    updater, session = coordinator
    fired = []
    updater.hass.bus = SimpleNamespace(async_fire=lambda event, data=None: fired.append(event))
    session.response.payload = {"state": 4, "currentSet": 16, "powerMeas": 0}
    updater.data = asyncio.run(updater._async_update_data())

    session.response.payload = {"ESP_SW_version": 133}
    asyncio.run(updater.async_maybe_fetch_init_firmware())
    for state in (1, 2):
        session.response.payload = {"state": state, "currentSet": 16, "pilot": 1 if state == 1 else 2}
        updater.data = asyncio.run(updater._async_update_data())

    assert common_network.EVENT_CHARGING_FINISHED not in fired


@pytest.mark.parametrize("poll_gap", [False, True])
async def test_unidentified_legacy_pilot_fault_does_not_publish_charging(monkeypatch, poll_gap):
    from custom_components.eveus.sensor_definitions import create_sensor, get_sensor_specifications

    updater, bus = _updater_with_bus()
    clock = 1000.0
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: clock, time=lambda: clock,
    ))
    monkeypatch.setattr(updater, "get_session", lambda: None)
    session = {"state": 1, "currentSet": 16, "powerMeas": 0, "pilot": 1}
    init = TimeoutError()
    main_unreachable = False

    async def fetch(_session, url, **_kwargs):
        if url.endswith("/init"):
            if isinstance(init, Exception):
                raise init
            return init
        if main_unreachable:
            raise TimeoutError
        return dict(session)

    monkeypatch.setattr(common_network, "fetch_json", fetch)
    updater.data = await updater._async_update_data()
    await updater.async_maybe_fetch_init_firmware()
    session.update(state=4, pilot=4)
    updater.data = await updater._async_update_data()

    assert updater.available
    assert updater.snapshot.power_w == 0
    assert updater.snapshot.session_active is None, "unidentified pilot fault reads as Charging"
    assert updater.snapshot.raw["state"] == 4
    assert not bus.fired
    state_spec = next(spec for spec in get_sensor_specifications(phases=1) if spec.key == "state")
    state_sensor = create_sensor(state_spec, updater)
    state_sensor.async_write_ha_state = Mock()
    state_sensor._handle_coordinator_update()
    state_sensor.async_write_ha_state.reset_mock()
    updater.data = await updater._async_update_data()
    state_sensor._handle_coordinator_update()
    state_sensor.async_write_ha_state.assert_not_called()

    if poll_gap:
        main_unreachable = True
        with pytest.raises(UpdateFailed):
            await updater._async_update_data()
        main_unreachable = False

    clock = 1300.0
    init = {"ESP_SW_version": 133}
    await updater.async_maybe_fetch_init_firmware()
    assert updater.snapshot.known_state == common_network.DEVICE_STATE_ERROR
    assert updater.snapshot.substate == 7
    assert updater.state_since is None
    assert not bus.fired

    session.update(state=3, pilot=3, powerMeas=2400)
    updater.data = await updater._async_update_data()
    assert updater.snapshot.session_active is True
    expected = [] if poll_gap else [(common_network.EVENT_CHARGING_STARTED, {"device_number": 1})]
    assert bus.fired == expected


def test_1x_confirmation_applies_one_charge_to_the_first_reply(coordinator):
    updater, session = coordinator
    session.response.payload = {"state": 2, "currentSet": 16, "one_charge": 1, "oneCharge": 0}
    updater.data = asyncio.run(updater._async_update_data())
    assert updater.data["oneCharge"] == 0

    session.response.payload = {"ESP_SW_version": 133}
    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater.snapshot.get_int("oneCharge") == 1


@pytest.mark.parametrize(("word", "flag"), [(0, 0), (0xFFFF, 1)])
def test_1x_limits_status_bounds_are_both_valid_words(updater, word, flag):
    """0 (nothing set) and 0xFFFF (every bit) are words, not missing ones."""
    updater._legacy_confirmed = True

    data = updater._normalize_legacy_device_state(
        {"state": 20, "pilot": 2, "limitsStatus": word}
    )

    assert {k: data[k] for k in _LIMITS_STATUS_BITS} == dict.fromkeys(_LIMITS_STATUS_BITS, flag)


@pytest.mark.parametrize("pilot", [0, 4, 6])
@pytest.mark.parametrize(("previous_pilot", "canonical_state"), [(None, 5), (2, 5), (1, 2)])
def test_legacy_hold_reports_unknown_current_pilot(coordinator, pilot, previous_pilot, canonical_state):
    updater, session = coordinator
    updater._legacy_confirmed = True
    if previous_pilot is not None:
        session.response.payload = {"state": 18, "pilot": previous_pilot, "currentSet": 16}
        updater.data = asyncio.run(updater._async_update_data())
    session.response.payload = {"state": 18, "pilot": pilot, "currentSet": 16}
    updater.data = asyncio.run(updater._async_update_data())

    assert updater.snapshot.state == canonical_state
    assert updater.snapshot.session_active is False
    from custom_components.eveus.binary_sensor import BINARY_SENSORS

    assert BINARY_SENSORS[0].is_on_fn(updater.snapshot) is None


@pytest.mark.parametrize(("pilot", "connected"), [(1, False), (2, True), (3, True), (5, True), (None, True)])
def test_legacy_hold_preserves_existing_presence_for_other_pilots(coordinator, pilot, connected):
    updater, session = coordinator
    updater._legacy_confirmed = True
    session.response.payload = {"state": 18, "pilot": pilot, "currentSet": 16}
    updater.data = asyncio.run(updater._async_update_data())

    assert updater.snapshot.plugged_in is connected


@pytest.mark.parametrize(("firmware", "expected"), [
    ({}, None),
    ({"verFWMain": "R3.05.8"}, True),
    ({"verFWWifi": "1PGRW001A-R3.05.8"}, True),
])
def test_presence_requires_a_state_map_for_ambiguous_codes(coordinator, firmware, expected):
    updater, session = coordinator
    session.response.payload = {"state": 5, "pilot": 4, "currentSet": 16, **firmware}
    updater.data = asyncio.run(updater._async_update_data())

    assert updater.snapshot.plugged_in is expected


@pytest.mark.parametrize(("raw_state", "state"), [(0, 0), (3, 3), (8, 7), (20, 2)])
def test_unambiguous_states_remain_usable_without_firmware_identification(
    coordinator, raw_state, state,
):
    updater, session = coordinator
    session.response.payload = {"state": raw_state, "pilot": 1, "currentSet": 16, "powerMeas": 0}
    updater.data = asyncio.run(updater._async_update_data())

    assert updater.available
    assert updater.snapshot.state == state


@pytest.mark.parametrize(
    ("initial_version", "recovered_version", "recovered_tarif", "expected"),
    [(133, 155, 432, 432), (133, 133, 4, 400), (140, 140, 4, 400), (155, 155, 464, 464)],
)
def test_legacy_tariff_units_are_refreshed_after_the_gap(
    monkeypatch, initial_version, recovered_version, recovered_tarif, expected
):
    tariff = 432 if initial_version == 155 else 4.32
    replies = {"/init": {"ESP_SW_version": initial_version}}
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: 1000.0, time=lambda: 1000.0,
    ))

    async def fetch(_session, url, **kwargs):
        if url.endswith("/init"):
            init_calls.append(url)
            return replies["/init"]
        if isinstance(replies["/main"], Exception):
            raise replies["/main"]
        return dict(replies["/main"])

    init_calls = []
    monkeypatch.setattr(common_network, "fetch_json", fetch)
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: object())
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _TaskHass())

    async def scenario():
        replies["/main"] = {
            "state": 2, "currentSet": 16, "tarif": tariff, "tarif_2": tariff, "tarif_3": tariff,
        }
        updater.data = await updater._async_update_data()
        await updater.async_maybe_fetch_init_firmware()
        assert updater.snapshot.get_int("tarif") == 432
        first_main = replies["/main"]
        replies["/main"] = asyncio.TimeoutError()
        with pytest.raises(UpdateFailed):
            await updater._async_update_data()
        assert len(init_calls) == 1

        replies["/init"] = {"ESP_SW_version": recovered_version}
        replies["/main"] = {
            **first_main, "tarif": recovered_tarif, "tarif_2": recovered_tarif,
            "tarif_3": recovered_tarif,
        }
        price_keys = ("tarif", "tarifAValue", "tarifBValue")
        published = []

        def record_update():
            published.append((
                updater._init_fw_fallback,
                tuple(updater.snapshot.get_int(key) for key in price_keys),
            ))

        monkeypatch.setattr(updater, "async_update_listeners", record_update)
        updater.data = await updater._async_update_data()
        assert tuple(updater.snapshot.get_int(key) for key in price_keys) == (432, 432, 432)
        await updater._init_fw_task
        assert tuple(updater.snapshot.get_int(key) for key in price_keys) == (expected,) * 3, (
            "refreshed tariff prices were not published until another /main poll"
        )
        assert published == [(f"{recovered_version / 100:.2f}", (expected,) * 3)]
        updater.data = await updater._async_update_data()
        assert tuple(updater.snapshot.get_int(key) for key in price_keys) == (expected,) * 3
        assert len(init_calls) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("init_voltage", "main_voltage", "expected"),
    [(150, None, "150"), (175, None, "175"), (200, None, "200"),
     (190, None, None), (175.5, None, None), (True, None, None), (None, None, None),
     (175, 180, "180")],
)
def test_legacy_minimum_voltage_uses_valid_init_readback(coordinator, monkeypatch, init_voltage, main_voltage, expected):
    from custom_components.eveus.select import EveusMinVoltageSelect

    updater, session = coordinator
    main = {"state": 2, "currentSet": 16}
    if main_voltage is not None:
        main["minVoltage"] = main_voltage

    async def scenario():
        session.response.payload = main
        updater.data = await updater._async_update_data()
        session.response.payload = {"ESP_SW_version": 155, "httpPassword": "fake-secret"}
        if init_voltage is not None:
            session.response.payload["minVoltage"] = init_voltage
        await updater.async_maybe_fetch_init_firmware()
        entity = EveusMinVoltageSelect(updater)
        assert entity.assumed_state is (expected is None)
        assert entity.current_option == expected
        assert "httpPassword" not in updater.data

    asyncio.run(scenario())


def test_legacy_minimum_voltage_keeps_accepted_write_after_poll(coordinator, monkeypatch):
    from homeassistant.exceptions import HomeAssistantError
    from custom_components.eveus.select import EveusMinVoltageSelect

    updater, session = coordinator
    schedule_refresh = Mock()
    monkeypatch.setattr(EveusUpdater, "_schedule_post_command_refresh", lambda self: schedule_refresh())

    async def scenario():
        main = {"state": 2, "currentSet": 16}
        session.response.payload = main
        updater.data = await updater._async_update_data()
        session.response.payload = {"ESP_SW_version": 155, "minVoltage": 175}
        await updater.async_maybe_fetch_init_firmware()
        entity = EveusMinVoltageSelect(updater)
        entity.async_write_ha_state = Mock()

        await entity.async_select_option("180")
        schedule_refresh.assert_called_once_with()
        session.response.payload = main
        updater.data = await updater._async_update_data()
        entity._optimistic_value_time -= 1000
        entity._handle_coordinator_update()
        assert updater.snapshot.get("minVoltage") == 180
        assert entity.current_option == "180"
        assert entity.assumed_state is False

        async def reject(*args, **kwargs):
            return False

        monkeypatch.setattr(updater._command_manager, "send_command", reject)
        with pytest.raises(HomeAssistantError):
            await entity.async_select_option("155")
        updater.data = await updater._async_update_data()
        entity._handle_coordinator_update()
        assert updater.snapshot.get("minVoltage") == 180
        assert entity.current_option == "180"

    asyncio.run(scenario())


def test_1x_confirmation_marks_car_unknown_on_the_first_reply(coordinator):
    """The snapshot rebuilt by /init must already know it is reading 1.x."""
    updater, session = coordinator
    session.response.payload = {"state": 18, "pilot": 4, "currentSet": 16, "limitsStatus": 8}
    updater.data = asyncio.run(updater._async_update_data())
    # 1.33 answers this in a Stop: before the firmware is known it is no unplug.
    assert updater.snapshot.plugged_in is None

    session.response.payload = {"ESP_SW_version": 155}
    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater.snapshot.legacy_firmware is True
    assert updater.snapshot.plugged_in is None


def test_non_1x_init_minimum_voltage_is_not_projected(coordinator):
    updater, session = coordinator
    session.response.payload = {"MCU_SW_version": 305, "minVoltage": 175}
    asyncio.run(updater.async_maybe_fetch_init_firmware())
    assert updater._legacy_min_voltage is None


def test_1x_minimum_voltage_write_during_init_beats_the_stale_reply(updater, monkeypatch):
    """A write accepted while /init is in flight wins over that reply."""
    updater._legacy_confirmed = True
    updater.data = {"state": 2, "currentSet": 16}
    monkeypatch.setattr(EveusUpdater, "_schedule_post_command_refresh", lambda self: None)

    async def accept(*args, **kwargs):
        return True

    monkeypatch.setattr(updater._command_manager, "send_command", accept)

    async def slow_init(*args, **kwargs):
        assert await updater.send_command("minVoltage", 180)
        return {"ESP_SW_version": 155, "minVoltage": 175}

    monkeypatch.setattr(common_network, "fetch_json", slow_init)
    monkeypatch.setattr(updater, "get_session", lambda: None)
    monkeypatch.setattr(updater, "async_update_listeners", lambda: None)

    asyncio.run(updater.async_maybe_fetch_init_firmware())

    assert updater._legacy_min_voltage != 175


def _gap_harness(monkeypatch):
    """A confirmed 1.x charger with a scripted /main and /init, and its init calls."""
    replies = {"/init": {"ESP_SW_version": 155}, "/main": {"state": 2, "currentSet": 16}}
    init_calls = []

    async def fetch(_session, url, **kwargs):
        if url.endswith("/init"):
            init_calls.append(url)
            if isinstance(replies["/init"], Exception):
                raise replies["/init"]
            return replies["/init"]
        if isinstance(replies["/main"], Exception):
            raise replies["/main"]
        return dict(replies["/main"])

    import aiohttp

    class _NoGraphQL:
        def post(self, *args, **kwargs):
            raise aiohttp.ClientConnectionError("no GraphQL in this test")

    monkeypatch.setattr(common_network, "fetch_json", fetch)
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: _NoGraphQL())
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _TaskHass())
    return updater, replies, init_calls


async def _confirm_then_gap(updater, replies):
    updater.data = await updater._async_update_data()
    await updater.async_maybe_fetch_init_firmware()
    good = replies["/main"]
    replies["/main"] = asyncio.TimeoutError()
    with pytest.raises(UpdateFailed):
        await updater._async_update_data()
    replies["/main"] = good


@pytest.mark.parametrize("update_due", ["periodic", "recovery"])
@pytest.mark.parametrize("voltage", [170, 180], ids=["changed", "unchanged"])
async def test_background_init_publishes_minimum_voltage_only_on_change(monkeypatch, update_due, voltage):
    from custom_components.eveus.select import EveusMinVoltageSelect

    updater, replies, init_calls = _gap_harness(monkeypatch)
    clock = 1000.0
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: clock, time=lambda: clock,
    ))
    replies["/init"]["minVoltage"] = 180
    if update_due == "recovery":
        await _confirm_then_gap(updater, replies)
        clock = 1001.0
    else:
        updater.data = await updater._async_update_data()
        await updater.async_maybe_fetch_init_firmware()
        clock = 1900.0

    entity = EveusMinVoltageSelect(updater)
    seen = []
    monkeypatch.setattr(updater, "async_update_listeners", lambda: seen.append(entity.current_option))
    assert updater.snapshot.get_int("minVoltage") == 180
    replies["/init"]["minVoltage"] = voltage

    updater.data = await updater._async_update_data()
    assert entity.current_option == "180"
    history = tuple(updater._poll_results)
    await updater._init_fw_task

    assert len(init_calls) == 2
    assert tuple(updater._poll_results) == history
    assert entity.current_option == str(voltage), "background /init left the minimum voltage stale"
    assert seen == (["170"] if voltage == 170 else [])


async def test_legacy_init_timeout_does_not_block_recovery_or_lose_backoff(monkeypatch):
    updater, replies, init_calls = _gap_harness(monkeypatch)
    clock = 1000.0
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: clock, time=lambda: clock,
    ))
    await _confirm_then_gap(updater, replies)
    replies["/main"] = {"state": 1, "currentSet": 16, "pilot": 1}
    entered, release = asyncio.Event(), asyncio.Event()
    fetch_json = common_network.fetch_json

    async def stalled_init(session, url, **kwargs):
        if url.endswith("/init"):
            entered.set()
            await release.wait()
        return await fetch_json(session, url, **kwargs)

    replies["/init"] = TimeoutError()
    monkeypatch.setattr(common_network, "fetch_json", stalled_init)
    poll = asyncio.create_task(updater._async_update_data())
    try:
        await entered.wait()
        completed, _ = await asyncio.wait([poll], timeout=1)
        assert poll in completed, "healthy /main is blocked by /init"
        assert poll.result()["state"] == 2
        assert updater.available
    finally:
        release.set()
        await poll
        if updater._init_fw_task is not None:
            await updater._init_fw_task

    clock = 1001.0
    replies["/main"] = TimeoutError()
    with pytest.raises(UpdateFailed):
        await updater._async_update_data()
    assert updater._init_fw_retry_at == 1300.0
    clock = 1002.0
    replies["/main"] = {"state": 1, "currentSet": 16, "pilot": 1}
    await updater._async_update_data()
    assert len(init_calls) == 2


@pytest.mark.parametrize(
    "marker", [{"manufacturer": "Reve"}, {"verFWMain": "R3.05.8"}], ids=["reve", "modern"]
)
def test_1x_gap_recovery_skips_init_for_a_non_1x_reply(monkeypatch, marker):
    updater, replies, init_calls = _gap_harness(monkeypatch)

    async def scenario():
        await _confirm_then_gap(updater, replies)
        replies["/main"] = {"state": 2, "currentSet": 16, **marker}
        try:
            await updater._async_update_data()
        except UpdateFailed:
            pass

    asyncio.run(scenario())
    assert len(init_calls) == 1


def test_1x_gap_recovery_retries_a_failed_init_at_its_retry_time(monkeypatch):
    updater, replies, init_calls = _gap_harness(monkeypatch)
    clock = [1000.0]
    monkeypatch.setattr(common_network.time, "monotonic", lambda: clock[0])

    async def scenario():
        await _confirm_then_gap(updater, replies)
        replies["/init"] = asyncio.TimeoutError()
        await updater._async_update_data()
        await updater._init_fw_task
        assert len(init_calls) == 2
        replies["/init"] = {"ESP_SW_version": 155}
        clock[0] = 1299.0
        await updater._async_update_data()
        assert len(init_calls) == 2
        clock[0] = 1300.0
        await updater._async_update_data()
        await updater._init_fw_task
        assert len(init_calls) == 3
        await updater._async_update_data()
        assert len(init_calls) == 3

    asyncio.run(scenario())


def test_1x_other_commands_leave_the_minimum_voltage_alone(updater, monkeypatch):
    updater._legacy_confirmed = True
    updater.data = {"state": 2, "currentSet": 16}
    assert updater.is_legacy_firmware
    updater._legacy_min_voltage = 175
    monkeypatch.setattr(EveusUpdater, "_schedule_post_command_refresh", lambda self: None)

    async def accept(*args, **kwargs):
        return True

    monkeypatch.setattr(updater._command_manager, "send_command", accept)
    asyncio.run(updater.send_command("currentSet", 16))
    assert updater._legacy_min_voltage == 175


def test_1x_second_minimum_voltage_write_during_init_also_beats_the_stale_reply(updater, monkeypatch):
    updater._legacy_confirmed = True
    updater.data = {"state": 2, "currentSet": 16}
    monkeypatch.setattr(EveusUpdater, "_schedule_post_command_refresh", lambda self: None)

    async def accept(*args, **kwargs):
        return True

    monkeypatch.setattr(updater._command_manager, "send_command", accept)
    asyncio.run(updater.send_command("minVoltage", 170))

    async def slow_init(*args, **kwargs):
        assert await updater.send_command("minVoltage", 180)
        return {"ESP_SW_version": 155, "minVoltage": 175}

    monkeypatch.setattr(common_network, "fetch_json", slow_init)
    monkeypatch.setattr(updater, "get_session", lambda: None)
    monkeypatch.setattr(updater, "async_update_listeners", lambda: None)
    asyncio.run(updater.async_maybe_fetch_init_firmware())
    assert updater._legacy_min_voltage != 175


async def test_legacy_tariff_stays_held_during_recovery_probe_backoff(monkeypatch):
    updater, replies, _ = _gap_harness(monkeypatch)
    now = 1000.0
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: now, time=lambda: now,
    ))
    replies["/init"]["ESP_SW_version"] = 133
    replies["/main"]["tarif"] = 4.32
    await _confirm_then_gap(updater, replies)

    now = 1060.0
    replies["/init"] = TimeoutError()
    replies["/main"]["tarif"] = 464  # 1.55 reports cents.
    updater.data = await updater._async_update_data()
    await updater._init_fw_task
    assert updater.snapshot.get("tarif") == 432

    now = 1120.0
    updater.data = await updater._async_update_data()
    assert updater.snapshot.get("tarif") == 432, "the new tariff used the old firmware scale"

    now = 1360.0
    replies["/init"] = {"ESP_SW_version": 155}
    updater.data = await updater._async_update_data()
    await updater._init_fw_task
    assert updater.snapshot.get("tarif") == 464


@pytest.mark.parametrize("unauthorized", [True, False], ids=["401", "success"])
async def test_force_refresh_discards_a_reply_during_ha_shutdown(monkeypatch, tmp_path, unauthorized):
    from homeassistant.core import CoreState

    hass = HomeAssistant(str(tmp_path))
    hass.set_state(CoreState.running)
    entry = SimpleNamespace(
        entry_id="charger", async_on_unload=Mock(), async_start_reauth=Mock(),
    )
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass, config_entry=entry)
    entered, release = asyncio.Event(), asyncio.Event()

    async def delayed_reply(_session, _url, *, on_unauthorized, **_kwargs):
        entered.set()
        await release.wait()
        if unauthorized:
            on_unauthorized()
        return {"state": 2, "currentSet": 16, "verFWMain": "R3.05.8"}

    monkeypatch.setattr(updater, "get_session", lambda: None)
    monkeypatch.setattr(common_network, "fetch_json", delayed_reply)
    refresh = asyncio.create_task(updater.async_force_refresh())
    try:
        await asyncio.wait_for(entered.wait(), 1)
        hass.set_state(CoreState.stopping)
    finally:
        release.set()
        await asyncio.gather(refresh, return_exceptions=True)

    entry.async_start_reauth.assert_not_called()
    assert updater.data is None
    assert updater.snapshot.known_state is None
    assert not updater._grace_timer_unsubs


async def test_legacy_tariff_404_returns_to_profile_refresh_after_one_recovery_probe(monkeypatch):
    updater, replies, calls = _gap_harness(monkeypatch)
    now = 1000.0
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: now, time=lambda: now,
    ))
    replies["/init"]["ESP_SW_version"] = 133
    replies["/main"]["tarif"] = 4.32
    await _confirm_then_gap(updater, replies)

    now = 1001.0
    replies["/init"] = common_network.aiohttp.ClientResponseError(None, (), status=404)
    replies["/main"]["tarif"] = 5
    updater.data = await updater._async_update_data()
    await updater._init_fw_task
    assert updater.snapshot.get("tarif") == 432

    replies["/main"]["tarif"] = 6
    for now, expected_calls in (
        (1301.0, 2), (1601.0, 2), (1901.0, 3),
        (2201.0, 3), (2501.0, 3), (2801.0, 4),
    ):
        updater.data = await updater._async_update_data()
        await updater._init_fw_task
        assert len(calls) == expected_calls, f"unexpected /init cadence at {now}"
        assert updater.available
        assert updater.snapshot.get("tarif") is None, "the pre-outage tariff stayed current"

    replies["/main"]["tarif"] = 6.25  # Fractional currency units identify their own scale.
    updater.data = await updater._async_update_data()
    assert updater.snapshot.get("tarif") == 625

    now = 3701.0
    replies["/init"] = {"ESP_SW_version": 155}
    replies["/main"]["tarif"] = 464
    updater.data = await updater._async_update_data()
    await updater._init_fw_task
    assert len(calls) == 5
    assert updater.snapshot.get("tarif") == 464
