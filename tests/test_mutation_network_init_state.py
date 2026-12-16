"""Mutation-kill tests: /init discovery state helpers of the coordinator."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME
from custom_components.eveus import common_network
from custom_components.eveus.common_network import (
    EveusUpdater,
    _possible_legacy_pilot_fault,
    _state_needs_firmware,
)
from custom_components.eveus.const import LEGACY_RAW_STATE_KEY
from custom_components.eveus.snapshot import EveusSnapshot


class _Bus:
    def __init__(self) -> None:
        self.fired: list[tuple[str, dict]] = []

    def async_fire(self, event: str, data: dict | None = None, *args, **kwargs) -> None:
        self.fired.append((event, data or {}))


def _updater() -> EveusUpdater:
    hass = SimpleNamespace(bus=_Bus(), is_stopping=False, loop=None)
    return EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)


def _publish(updater: EveusUpdater, data: dict, **parse_kwargs) -> None:
    """Hand the coordinator a poll the way ``_async_update_data`` leaves it."""
    updater.data = data
    updater._snapshot = EveusSnapshot.parse(data, **parse_kwargs)


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"state": 1}, True),
        ({"state": 2}, True),
        ({"state": 4}, True),
        ({"state": 7}, True),
        ({"state": 0}, False),
        ({"state": 3, "powerMeas": 1500}, True),
        ({"state": 3, "curMeas1": 12}, True),
        ({"state": 3, "powerMeas": 0}, False),
        ({"state": 3}, False),
        ({"state": 0, "powerMeas": 1500}, False),
        ({"state": 20, "powerMeas": 1500}, False),
        ({}, False),
    ],
)
def test_state_needs_firmware(data, expected):
    assert _state_needs_firmware(data) is expected


@pytest.mark.parametrize(
    ("state", "pilot", "expected"),
    [
        (4, 4, True),
        (5, 5, True),
        (6, 6, True),
        (4, 5, False),
        (5, 4, False),
        (3, 3, False),
        (7, 7, False),
        (0, 0, False),
        (4, None, False),
    ],
)
def test_possible_legacy_pilot_fault(state, pilot, expected):
    data = {"state": state}
    if pilot is not None:
        data["pilot"] = pilot
    assert _possible_legacy_pilot_fault(data) is expected


_SINCE = datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc)


def _seeded(known_state: int) -> EveusUpdater:
    updater = _updater()
    updater._snapshot = EveusSnapshot.parse({"state": known_state, "currentSet": 16})
    updater._last_observed_state = 99
    updater._event_prev_state = 99
    updater._state_since_state = known_state
    updater._state_since = _SINCE
    return updater


def test_seed_sets_event_and_burst_baseline_to_the_current_state():
    updater = _seeded(4)

    updater._seed_init_event_state({"state": 4, "currentSet": 16}, None)

    assert updater._last_observed_state == 4
    assert updater._event_prev_state == 4


def test_seed_keeps_state_since_when_the_state_did_not_change():
    updater = _seeded(4)

    updater._seed_init_event_state({"state": 4}, 4)

    assert updater._state_since == _SINCE


def test_seed_keeps_state_since_when_there_was_no_previous_state():
    updater = _seeded(4)

    updater._seed_init_event_state({"state": 4}, None)

    assert updater._state_since == _SINCE


def test_seed_forgets_state_since_when_the_state_changed():
    updater = _seeded(3)

    updater._seed_init_event_state({"state": 3}, 2)

    assert updater._state_since is None
    assert updater._state_since_state == 3


# ---------------------------------------------------------------------------
# Scripted charger: /main and /init replies served through ``fetch_json``.
# ---------------------------------------------------------------------------


class _Charger:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.main: dict = {}
        self.init: object = {}
        self.during_init = None
        self.init_calls = 0
        self.main_error: Exception | None = None
        self.requests: list[tuple[str, dict]] = []
        monkeypatch.setattr(common_network, "fetch_json", self._fetch)
        monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: object())
        self.tasks: list = []
        hass = SimpleNamespace(
            bus=_Bus(), is_stopping=False, loop=None,
            async_create_background_task=self._background,
        )
        self.updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass)
        self.updater._model = "32A"
        self.updater.update_interval = None
        self.listener = Mock()
        self.updater.async_add_listener(self.listener)

    def _background(self, coro, name):
        task = asyncio.ensure_future(coro)
        self.tasks.append(task)
        return task

    async def _fetch(self, _session, url, **kwargs):
        self.requests.append((url, kwargs))
        if url.endswith("/init"):
            self.init_calls += 1
            if self.during_init is not None:
                self.during_init()
            if isinstance(self.init, Exception):
                raise self.init
            return dict(self.init)
        if self.main_error is not None:
            raise self.main_error
        return dict(self.main)

    async def poll(self) -> dict:
        self.updater.data = await self.updater._async_update_data()
        return self.updater.data


@pytest.fixture
def charger(monkeypatch: pytest.MonkeyPatch) -> _Charger:
    return _Charger(monkeypatch)


async def test_discovery_resolves_an_ambiguous_state_and_seeds_events(charger):
    updater = charger.updater
    charger.main = {"state": 3, "currentSet": 16, "powerMeas": 1500, "pilot": 3}
    await charger.poll()
    assert updater.snapshot.state is None
    charger.listener.reset_mock()

    charger.init = {"ESP_SW_version": 155}
    await updater.async_maybe_fetch_init_firmware()

    assert updater.snapshot.state == 4
    assert updater.snapshot.legacy_firmware is True
    assert updater.data["state"] == 4
    assert updater.data[LEGACY_RAW_STATE_KEY] == 3
    assert updater._event_prev_state == 4
    assert updater._last_observed_state == 4
    charger.listener.assert_called_once()


async def test_discovery_after_a_known_standby_forgets_the_state_since(charger):
    updater = charger.updater
    updater._init_fw_failures = 3  # discovery no longer defers the state
    charger.main = {"state": 2, "currentSet": 16, "pilot": 2}
    await charger.poll()
    assert updater.snapshot.state == 2
    charger.listener.reset_mock()

    charger.init = {"ESP_SW_version": 155}
    await updater.async_maybe_fetch_init_firmware()

    assert updater.snapshot.state == 3
    assert updater.state_since is None
    charger.listener.assert_called_once()


async def test_discovery_keeps_the_state_of_a_charger_that_stopped_by_the_user(charger):
    """A reading already translated keeps its raw code for the control mapping."""
    updater = charger.updater
    charger.main = {"state": 20, "currentSet": 16, "pilot": 2}
    await charger.poll()
    assert updater.data[LEGACY_RAW_STATE_KEY] == 20

    charger.init = {"ESP_SW_version": 155}
    await updater.async_maybe_fetch_init_firmware()

    assert updater.snapshot.get_int("evseEnabled") == 1


async def test_unconfirmed_pilot_fault_stays_undecided_after_a_missing_init(charger):
    updater = charger.updater
    charger.main = {"state": 4, "currentSet": 16, "pilot": 4}
    await charger.poll()
    assert updater.snapshot.state is None
    charger.listener.reset_mock()

    charger.init = {}  # /init without any version: nothing is confirmed
    await updater.async_maybe_fetch_init_firmware()

    assert updater.is_legacy_firmware is False
    assert updater.snapshot.state is None
    charger.listener.assert_not_called()


async def test_known_state_is_not_republished_when_discovery_confirms_nothing(charger):
    updater = charger.updater
    updater._init_fw_failures = 3
    charger.main = {"state": 2, "currentSet": 16, "pilot": 2}
    await charger.poll()
    assert updater.snapshot.state == 2
    charger.listener.reset_mock()

    charger.init = {}
    await updater.async_maybe_fetch_init_firmware()

    assert updater.snapshot.state == 2
    charger.listener.assert_not_called()


# ---------------------------------------------------------------------------
# A reconnect refreshes the profile and republishes the held reading.
# ---------------------------------------------------------------------------


async def _unconfirmed_standby(charger: _Charger) -> EveusUpdater:
    updater = charger.updater
    updater._init_fw_failures = 3
    charger.main = {"state": 2, "currentSet": 16, "pilot": 2}
    await charger.poll()
    assert updater.snapshot.state == 2
    assert updater.snapshot.legacy_firmware is False
    updater._event_prev_state = 99
    updater._last_observed_state = 99
    charger.listener.reset_mock()
    return updater


async def test_reconnect_that_confirms_the_map_republishes_the_held_reading(charger):
    updater = await _unconfirmed_standby(charger)

    charger.init = {"ESP_SW_version": 155}
    await updater.async_maybe_fetch_init_firmware(reconnect=True)

    snapshot = updater.snapshot
    assert snapshot.state == 3
    assert snapshot.legacy_firmware is True
    assert snapshot.model == "32A"
    assert updater.data["state"] == 3
    assert updater.data[LEGACY_RAW_STATE_KEY] == 2
    assert updater._event_prev_state == 3
    assert updater._last_observed_state == 3
    assert updater.state_since is None
    charger.listener.assert_called_once()


async def test_reconnect_does_not_seed_events_while_the_charger_is_unavailable(charger):
    updater = await _unconfirmed_standby(charger)
    updater._device_available = False

    charger.init = {"ESP_SW_version": 155}
    await updater.async_maybe_fetch_init_firmware(reconnect=True)

    assert updater.snapshot.state == 3
    assert updater._event_prev_state == 99
    assert updater._last_observed_state == 99
    charger.listener.assert_called_once()


async def test_reconnect_with_the_same_map_does_not_seed_events(charger):
    updater = charger.updater
    charger.main = {"state": 2, "currentSet": 16, "pilot": 2}
    await charger.poll()
    charger.init = {"ESP_SW_version": 155, "minVoltage": 175}
    await updater.async_maybe_fetch_init_firmware()
    assert updater.snapshot.legacy_firmware is True
    updater._event_prev_state = 99
    updater._last_observed_state = 99
    charger.listener.reset_mock()

    charger.init = {"ESP_SW_version": 155, "minVoltage": 200}
    await updater.async_maybe_fetch_init_firmware(reconnect=True)

    assert updater._legacy_min_voltage == 200
    assert updater.snapshot.get_int("minVoltage") == 200
    assert updater._event_prev_state == 99
    assert updater._last_observed_state == 99
    charger.listener.assert_called_once()


async def test_refresh_without_a_polled_legacy_reply_publishes_nothing(charger):
    updater = charger.updater
    charger.main = {"state": 2, "currentSet": 16, "pilot": 2}
    await charger.poll()
    updater._legacy_raw_main = None
    updater._legacy_confirmed = True
    charger.listener.reset_mock()
    before = updater.data

    updater._publish_refreshed_legacy_state((None, None, None, False, False))

    assert updater.data is before
    charger.listener.assert_not_called()


async def test_refresh_without_held_data_publishes_nothing(charger):
    updater = charger.updater
    updater._legacy_raw_main = {"state": 2, "currentSet": 16}
    updater._legacy_confirmed = True
    assert updater.data is None

    updater._publish_refreshed_legacy_state((None, None, None, False, False))

    assert updater.data is None
    charger.listener.assert_not_called()


# ---------------------------------------------------------------------------
# What the /init reply decides.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag", ["_modern_firmware_seen", "_reve_seen"])
async def test_init_reply_that_arrives_after_a_newer_main_is_dropped(charger, flag):
    updater = charger.updater
    charger.main = {"state": 2, "currentSet": 16}
    await charger.poll()
    updater._probe_fw_on_first_success = True
    updater._init_fw_retry_at = 12345.0
    charger.init = {"ESP_SW_version": 155}
    charger.during_init = lambda: setattr(updater, flag, True)

    await updater.async_maybe_fetch_init_firmware()

    assert updater._init_fw_fetch_done is True
    assert updater._probe_fw_on_first_success is False
    assert updater._init_fw_retry_at is None
    assert updater._init_fw_version is None
    assert updater._legacy_confirmed is False


async def test_a_failed_init_is_counted_once_and_retried_later(charger):
    updater = charger.updater
    charger.main = {"state": 2, "currentSet": 16}
    await charger.poll()
    charger.init = asyncio.TimeoutError()

    await updater.async_maybe_fetch_init_firmware()

    assert updater._init_fw_failures == 1
    assert updater._init_fw_fetch_done is False
    assert updater._probe_fw_on_first_success is True
    assert updater._init_fw_retry_at is not None
    assert updater._init_fw_retry_at > common_network.time.monotonic()


async def test_an_init_without_a_version_ends_discovery_and_clears_the_retry(charger):
    updater = charger.updater
    charger.main = {"state": 2, "currentSet": 16}
    await charger.poll()
    updater._probe_fw_on_first_success = True
    updater._init_fw_retry_at = 12345.0
    charger.init = {"unrelated": 1}

    await updater.async_maybe_fetch_init_firmware()

    assert updater._init_fw_fetch_done is True
    assert updater._init_fw_retry_at is None
    assert updater._probe_fw_on_first_success is False


@pytest.mark.parametrize(
    ("init", "confirmed", "modern"),
    [
        ({"ESP_SW_version": 350}, True, False),
        ({"MCU_SW_version": 250}, False, False),
        ({"MCU_SW_version": 300}, False, True),
        ({"MCU_SW_version": 155}, True, False),
    ],
)
async def test_init_version_decides_confirmation_and_modern_map(charger, init, confirmed, modern):
    updater = charger.updater
    charger.main = {"state": 2, "currentSet": 16}
    await charger.poll()
    charger.init = init

    await updater.async_maybe_fetch_init_firmware()

    assert updater._legacy_confirmed is confirmed
    assert updater._modern_firmware_seen is modern


# ---------------------------------------------------------------------------
# The single in-flight /init probe.
# ---------------------------------------------------------------------------


def _probe_updater() -> tuple[EveusUpdater, Mock]:
    updater = _updater()
    spawn = Mock(return_value=Mock(done=Mock(return_value=False)))
    updater.hass.async_create_background_task = spawn
    updater.async_maybe_fetch_init_firmware = Mock(return_value=None)
    updater._run_deferred_init_probe = Mock(return_value=None)
    return updater, spawn


def test_probe_is_not_started_while_shutting_down():
    updater, spawn = _probe_updater()
    updater._shutting_down = True

    updater._start_init_firmware_probe()

    spawn.assert_not_called()


def test_probe_is_not_started_after_discovery_finished():
    updater, spawn = _probe_updater()
    updater._init_fw_fetch_done = True

    updater._start_init_firmware_probe()

    spawn.assert_not_called()


def test_probe_starts_when_idle_and_a_reconnect_probe_even_after_discovery():
    updater, spawn = _probe_updater()
    updater._init_fw_fetch_done = True

    updater._start_init_firmware_probe(reconnect=True)

    spawn.assert_called_once()
    updater.async_maybe_fetch_init_firmware.assert_called_once_with(reconnect=True)


def test_probe_is_not_started_while_one_is_in_flight():
    updater, spawn = _probe_updater()
    updater._init_fw_task = Mock(done=Mock(return_value=False))

    updater._start_init_firmware_probe()

    spawn.assert_not_called()


@pytest.mark.parametrize("restored_on", [False, True], ids=["fresh", "restored_on"])
async def test_an_unidentified_charger_hides_its_stop_flag_with_an_ambiguous_state(charger, restored_on):
    """1.33 keeps evseEnabled at 1 while charging: before /init answers, the
    flag means nothing, so the Stop switch must not read it as a stop."""
    import json
    from pathlib import Path

    from custom_components.eveus.switch import BaseSwitchEntity, SWITCH_DESCRIPTIONS

    updater = charger.updater
    stop = BaseSwitchEntity(updater, next(d for d in SWITCH_DESCRIPTIONS if d.key == "stop_charging"))
    stop.async_write_ha_state = Mock()
    charger.main = json.loads(
        (Path(__file__).parent / "fixtures" / "fw133_charging_main.json").read_text()
    )
    charger.init = asyncio.TimeoutError()
    await charger.poll()
    if restored_on:
        await stop._async_restore_state(SimpleNamespace(state="on"))
    for attempt in range(3):
        updater._init_fw_retry_at = None
        await updater.async_maybe_fetch_init_firmware()
        await charger.poll()
        assert updater.snapshot.state == (None if attempt < 2 else 3)
        assert updater.write_profile_pending
        stop._handle_coordinator_update()
        assert stop.is_on is None

    charger.init = {"ESP_SW_version": 133}
    updater._init_fw_retry_at = None
    await updater.async_maybe_fetch_init_firmware()
    stop._handle_coordinator_update()
    assert stop.is_on is False
