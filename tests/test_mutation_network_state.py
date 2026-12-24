"""Mutation-kill tests: coordinator construction, storage and poll bookkeeping."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from conftest import TEST_HOST, TEST_PASSWORD, TEST_USERNAME
from custom_components.eveus import common_network
from custom_components.eveus.common_network import (
    _MANUAL_MODE_STORAGE_KEY,
    _R3018_WIFI_STORAGE_KEY,
    EveusUnreachable,
    EveusUpdater,
)
from custom_components.eveus.const import (
    CHARGING_UPDATE_INTERVAL,
    LEGACY_RAW_STATE_KEY,
)

from test_mutation_network_init_state import _Charger

_LOGGER_NAME = "custom_components.eveus.common_network"


class _Hass:
    loop = None


def _plain() -> EveusUpdater:
    return EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass())


@pytest.fixture
def charger(monkeypatch: pytest.MonkeyPatch) -> _Charger:
    return _Charger(monkeypatch)


# ---------------------------------------------------------------------------
# Construction.
# ---------------------------------------------------------------------------


def test_coordinator_name_carries_the_device_number_only_when_given():
    assert _plain().name == "Eveus EV Charger"
    numbered = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), device_number=2)
    assert numbered.name == "Eveus EV Charger 2"


def test_a_new_coordinator_has_polled_nothing_and_knows_no_wifi_firmware():
    updater = _plain()

    assert updater.poll_sequence == 0
    assert updater.polls_started == 0
    assert updater.wifi_firmware is None
    assert updater._meter_saved == {}


async def test_the_first_meter_reading_is_not_a_reset_of_nothing():
    updater = _plain()
    store = Mock(async_save=AsyncMock())
    updater._meter_store = store

    assert await updater._persist_meter_reset({"totalEnergy": 5.0}) is False
    store.async_save.assert_not_called()


def test_a_reve_charger_has_no_stop_readback_before_its_first_poll():
    updater = _plain()
    assert updater.stop_readback is True
    updater._reve_seen = True
    assert updater.stop_readback is False


# ---------------------------------------------------------------------------
# Pre-R3 control projection from the raw /main reply.
# ---------------------------------------------------------------------------


def test_projection_takes_the_voltage_and_prices_from_the_raw_reply():
    updater = _plain()
    data = {
        "minVoltage": 150, "tarif": 1, "tarifAValue": 2, "tarifAEnable": 0,
        "tarif_2_status": 1, "current_tarif": 1,
    }
    raw = {"minVoltage": 200, "tarif": 5, "tarif_2": 3, "tarif_3": 1}

    updater._project_legacy_init_controls(data, raw)

    assert data["minVoltage"] == 200
    assert (data["tarif"], data["tarifAValue"], data["tarifBValue"]) == (5, 3, 1)
    assert data["tarifAEnable"] == 1
    assert data["activeTarif"] == 1


def test_projection_removes_what_the_raw_reply_does_not_carry():
    updater = _plain()
    data = {
        "minVoltage": 150, "tarif": 9, "tarif_2": 4, "tarif_3": 4,
        "tarifAValue": 5, "tarifBValue": 5, "tarifAEnable": 1, "activeTarif": 1,
    }

    updater._project_legacy_init_controls(data, {})

    assert data == {}


def test_projection_keeps_the_voltage_read_from_init_when_main_has_none():
    updater = _plain()
    updater._legacy_min_voltage = 175
    data = {"minVoltage": 150}

    updater._project_legacy_init_controls(data, {})

    assert data["minVoltage"] == 175


def test_projection_reads_every_price_even_when_the_first_is_missing():
    updater = _plain()
    data: dict = {}

    updater._project_legacy_init_controls(data, {"tarif_2": 3})

    assert data == {"tarif_2": 3, "tarifAValue": 3}


# ---------------------------------------------------------------------------
# Saved REVE limits and manual mode.
# ---------------------------------------------------------------------------


class _LoadStore:
    saved: object = None

    def __init__(self, hass, version, key):
        pass

    async def async_load(self):
        return _LoadStore.saved


def _entry_updater(monkeypatch: pytest.MonkeyPatch, saved: object) -> EveusUpdater:
    monkeypatch.setattr(common_network, "Store", _LoadStore)
    monkeypatch.setattr(_LoadStore, "saved", saved)
    return EveusUpdater(
        TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(),
        config_entry=SimpleNamespace(entry_id="e1", async_on_unload=lambda callback: None),
    )


async def test_the_saved_wifi_host_is_kept_for_the_next_save(monkeypatch):
    updater = _entry_updater(monkeypatch, {_R3018_WIFI_STORAGE_KEY: TEST_HOST})

    await updater.async_load_reve_limits()

    assert updater.wifi_firmware == "R3.01.8"
    assert updater._limits_saved[_R3018_WIFI_STORAGE_KEY] == TEST_HOST


@pytest.mark.parametrize("started_at", [0, 0.5, 1000.0])
async def test_a_saved_manual_mode_start_inside_the_past_is_loaded(monkeypatch, started_at):
    updater = _entry_updater(monkeypatch, {_MANUAL_MODE_STORAGE_KEY: started_at})
    monkeypatch.setattr(
        common_network, "time", SimpleNamespace(time=lambda: 1000.0, monotonic=lambda: 0.0)
    )

    await updater.async_load_reve_limits()

    assert updater._manual_mode_loaded is True
    assert updater._limits_saved[_MANUAL_MODE_STORAGE_KEY] == started_at
    assert updater._reve.manual_mode.started_at == (started_at or None)


@pytest.mark.parametrize("started_at", [-1, 1000.1, "10", True, None])
async def test_a_saved_manual_mode_start_outside_the_past_is_ignored(monkeypatch, started_at):
    updater = _entry_updater(monkeypatch, {_MANUAL_MODE_STORAGE_KEY: started_at})
    monkeypatch.setattr(
        common_network, "time", SimpleNamespace(time=lambda: 1000.0, monotonic=lambda: 0.0)
    )

    await updater.async_load_reve_limits()

    assert updater._manual_mode_loaded is False
    assert _MANUAL_MODE_STORAGE_KEY not in updater._limits_saved
    assert updater._reve.manual_mode.started_at is None


@pytest.mark.parametrize(("age", "restored"), [(5, True), (5000, False)])
async def test_a_saved_manual_mode_start_must_fit_the_reported_session(monkeypatch, age, restored):
    updater = _entry_updater(monkeypatch, {_MANUAL_MODE_STORAGE_KEY: 1000.0 - age})
    monkeypatch.setattr(
        common_network, "time", SimpleNamespace(time=lambda: 1000.0, monotonic=lambda: 0.0)
    )
    updater._reve.manual_mode.observe({"state": 4, "sessionTime": 10})

    await updater.async_load_reve_limits()

    started_at = updater._reve.manual_mode.started_at
    assert (started_at == 1000.0 - age) is restored


def test_storage_values_keep_a_zero_manual_mode_marker_once_saved():
    updater = _plain()
    updater._limits_saved = {_MANUAL_MODE_STORAGE_KEY: 5.0}
    assert updater._reve.manual_mode.started_at is None

    assert updater._reve_storage_values()[_MANUAL_MODE_STORAGE_KEY] == 0


# ---------------------------------------------------------------------------
# REVE schedules as the Not Charging Reason sensor reads them.
# ---------------------------------------------------------------------------


def test_schedule_on_is_false_for_a_charger_that_is_not_reve():
    updater = _plain()

    assert updater._reve_schedule_on({"sh1Enabled": 1, "sh2Enabled": 1}) is False


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"sh1Enabled": 1, "sh2Enabled": 0}, True),
        ({"sh1Enabled": 0, "sh2Enabled": 1}, True),
        ({"sh1Enabled": 0, "sh2Enabled": 0}, False),
        ({}, False),
    ],
)
def test_schedule_on_reads_the_first_two_schedules_from_their_fields(data, expected):
    updater = _plain()
    updater._reve_seen = True

    assert updater._reve_schedule_on(data) is expected


@pytest.mark.parametrize(
    ("schedules", "expected"),
    [
        (({"enabled": False}, {"enabled": True}), True),
        (({"enabled": False},), False),
        ((), False),
        (None, False),
    ],
)
def test_schedule_on_reads_the_other_schedules_as_last_read(schedules, expected):
    updater = _plain()
    updater._reve_seen = True
    updater.reve_schedules = lambda: schedules

    assert updater._reve_schedule_on({"sh1Enabled": 0, "sh2Enabled": 0}) is expected


# ---------------------------------------------------------------------------
# A meter reset is written at once.
# ---------------------------------------------------------------------------


_RESET = {"reset_at": {"totalEnergy": "2026-12-24T10:00:00+00:00"}}


def _meter_updater(saved: dict, *, fail: bool = False) -> tuple[EveusUpdater, Mock]:
    updater = _plain()
    store = Mock(async_save=AsyncMock(side_effect=OSError("disk") if fail else None))
    updater._meter_store = store
    updater._meter_saved = saved
    return updater, store


async def test_without_a_store_a_reset_is_not_written():
    updater = _plain()
    updater._meter_store = None

    assert await updater._persist_meter_reset({"totalEnergy": 1.0} | _RESET) is False


async def test_a_reset_is_not_written_while_shutting_down():
    updater, store = _meter_updater({"totalEnergy": 10.0})
    updater._shutting_down = True

    assert await updater._persist_meter_reset({"totalEnergy": 1.0} | _RESET) is False
    store.async_save.assert_not_called()


async def test_a_meter_that_did_not_drop_is_not_a_reset():
    updater, store = _meter_updater({"totalEnergy": 10.0})

    assert await updater._persist_meter_reset({"totalEnergy": 10.0, "other": 1.0}) is False
    store.async_save.assert_not_called()


async def test_a_dropped_meter_is_written_and_becomes_the_saved_reading():
    updater, store = _meter_updater({"totalEnergy": 10.0})
    baseline = {"totalEnergy": 1.0} | _RESET

    assert await updater._persist_meter_reset(baseline) is True

    store.async_save.assert_awaited_once_with(baseline)
    assert updater._meter_saved == baseline


async def test_a_reset_that_could_not_be_written_is_reported_and_not_remembered():
    updater, _ = _meter_updater({"totalEnergy": 10.0}, fail=True)

    assert await updater._persist_meter_reset({"totalEnergy": 1.0} | _RESET) is False
    assert updater._meter_saved == {"totalEnergy": 10.0}


# ---------------------------------------------------------------------------
# Bookkeeping of one poll.
# ---------------------------------------------------------------------------


def test_a_success_counts_one_poll_and_clears_the_outage_flags():
    updater = _plain()
    updater._silent_mode = True
    updater._offline_announced = True
    updater._last_error = "TimeoutError"
    updater._next_poll_attempt = 123.0

    updater._record_success(0.1, {"state": 2})
    updater._record_success(0.1, {"state": 2})

    assert updater.poll_sequence == 2
    assert updater._silent_mode is False
    assert updater._offline_announced is False
    assert updater._last_error is None
    assert updater._next_poll_attempt == 0.0


def test_an_ambiguous_success_polls_fast_on_power_and_forgets_the_state():
    updater = _plain()
    updater._last_observed_state = 4
    data = {"state": 3, "powerMeas": 1500}

    updater._record_success(0.1, data, state_ambiguous=True)

    assert updater.update_interval == timedelta(seconds=CHARGING_UPDATE_INTERVAL)
    assert updater._last_observed_state is None


def test_an_unambiguous_success_reads_the_state_for_the_cadence():
    updater = _plain()
    data = {"state": 3, "powerMeas": 1500}

    updater._record_success(0.1, data)

    assert updater.update_interval != timedelta(seconds=CHARGING_UPDATE_INTERVAL)


def test_a_failure_lowers_the_success_rate():
    updater = _plain()

    updater._record_failure(asyncio.TimeoutError())

    assert updater.connection_quality["success_rate"] == 0.0


@pytest.mark.parametrize(("before", "silent"), [(19, False), (20, True)])
def test_silent_mode_starts_after_twenty_consecutive_failures(before, silent):
    updater = _plain()
    updater._consecutive_failures = before

    updater._record_failure(asyncio.TimeoutError())

    assert updater._silent_mode is silent


def test_a_retry_interval_that_was_never_kept_leaves_the_cadence_alone():
    updater = _plain()
    updater._ever_succeeded = True
    updater._consecutive_failures = 1
    before = updater.update_interval

    updater._record_failure(asyncio.TimeoutError())

    assert updater.update_interval == before


def test_a_success_forgets_the_kept_retry_interval():
    updater = _plain()
    updater._interval_before_retry = timedelta(seconds=5)

    updater._record_success(0.1, {"state": 2})
    updater._ever_succeeded = True
    updater._consecutive_failures = 1
    before = updater.update_interval
    updater._record_failure(asyncio.TimeoutError())

    assert updater.update_interval == before


def _offline_updater() -> EveusUpdater:
    updater = _plain()
    updater._last_success_time -= 700
    updater._last_success_monotonic = common_network.time.monotonic() - 700
    updater._consecutive_failures = 10
    return updater


def test_the_offline_notice_is_logged_once(caplog):
    updater = _offline_updater()

    with caplog.at_level(logging.DEBUG, logger=_LOGGER_NAME):
        updater._record_failure(asyncio.TimeoutError())
        updater._record_failure(asyncio.TimeoutError())

    notices = [r for r in caplog.records if "appears offline" in r.getMessage()]
    assert len(notices) == 1


def test_a_connection_issue_is_logged_unless_silent(caplog):
    updater = _plain()
    with caplog.at_level(logging.DEBUG, logger=_LOGGER_NAME):
        updater._record_failure(asyncio.TimeoutError())
    assert any("connection issue" in r.getMessage() for r in caplog.records)

    caplog.clear()
    silent = _plain()
    silent._silent_mode = True
    with caplog.at_level(logging.DEBUG, logger=_LOGGER_NAME):
        silent._record_failure(asyncio.TimeoutError())
    assert not any("connection issue" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# One scheduled poll.
# ---------------------------------------------------------------------------


async def test_the_first_poll_is_counted_when_it_asks_the_charger(charger):
    charger.main = {"state": 2, "currentSet": 16}

    await charger.poll()

    assert charger.updater.polls_started == 1
    assert charger.updater.poll_sequence == 1


async def test_a_poll_exactly_at_the_backoff_end_is_made(charger, monkeypatch):
    charger.main = {"state": 2, "currentSet": 16}
    monkeypatch.setattr(
        common_network, "time", SimpleNamespace(
            monotonic=lambda: 1000.0, time=lambda: 1.7e9,
        ),
    )
    charger.updater._next_poll_attempt = 1000.0

    data = await charger.updater._async_update_data()

    assert data["state"] == 2


async def test_a_poll_inside_the_backoff_is_skipped_with_a_reason(charger):
    charger.updater._next_poll_attempt = common_network.time.monotonic() + 5

    with pytest.raises(UpdateFailed, match="^Skipping Eveus poll during offline backoff$"):
        await charger.updater._async_update_data()


async def test_a_modern_charger_is_not_read_as_pre_r3_even_if_confirmed_earlier(charger):
    updater = charger.updater
    updater._legacy_confirmed = True
    updater._modern_firmware_seen = True
    charger.main = {"state": 2, "currentSet": 16}

    await charger.poll()

    assert updater.snapshot.legacy_firmware is False


async def test_a_confirmed_classic_charger_is_read_as_pre_r3(charger):
    updater = charger.updater
    updater._legacy_confirmed = True
    charger.main = {"state": 2, "currentSet": 16}

    await charger.poll()

    assert updater.snapshot.legacy_firmware is True
    assert updater.data[LEGACY_RAW_STATE_KEY] == 2


@pytest.mark.parametrize(
    ("wifi", "expected"),
    [
        ("1PGRW001A-R3.05.8", "R3.05.8"),
        ("1PGRW001A-extra-r3.05.9", "R3.05.9"),
        ("R3.05.8", "R3.05.8"),
        ("1PGRW001A-garbage", None),
    ],
)
async def test_the_wifi_firmware_is_the_version_after_the_last_dash(charger, wifi, expected):
    charger.main = {"state": 2, "currentSet": 16, "verFWWifi": wifi}

    await charger.poll()

    assert charger.updater.wifi_firmware == expected


async def test_a_reve_charger_has_no_classic_wifi_firmware(charger, monkeypatch):
    updater = charger.updater
    updater._reve_seen = True
    updater.wifi_firmware = "R3.01.8"
    monkeypatch.setattr(
        updater, "_poll_charger",
        AsyncMock(return_value=({"state": 2, "currentSet": 16}, 0.1, frozenset(), False)),
    )

    await updater._async_update_data()

    assert updater.wifi_firmware is None


async def test_a_timeout_names_its_type_in_the_unreachable_error(charger, monkeypatch):
    monkeypatch.setattr(
        charger.updater, "_poll_charger", AsyncMock(side_effect=asyncio.TimeoutError())
    )

    with pytest.raises(EveusUnreachable) as caught:
        await charger.updater._async_update_data()

    assert str(caught.value) == "Eveus connection issue: TimeoutError"


# ---------------------------------------------------------------------------
# Reading /main.
# ---------------------------------------------------------------------------


async def test_main_is_read_with_the_charger_credentials(charger):
    charger.main = {"state": 2, "currentSet": 16}

    await charger.poll()

    url, kwargs = charger.requests[-1]
    assert url.endswith("/main")
    assert kwargs["auth"] is charger.updater.basic_auth
    assert charger.updater.basic_auth is not None


@pytest.mark.parametrize("status", [400, 404, 500])
async def test_a_main_that_answers_an_http_error_is_tried_as_reve(charger, monkeypatch, status):
    updater = charger.updater
    reply = {"state": 2, "currentSet": 16, "verFWWifi": "1PGRW001A-R3.05.8"}
    charger.main_error = aiohttp.ClientResponseError(
        SimpleNamespace(real_url="http://x"), (), status=status,
    )
    monkeypatch.setattr(updater, "_reve_without_main", AsyncMock(return_value=(reply, 0.2)))
    monkeypatch.setattr(updater._reve, "refresh_if_due", AsyncMock())

    new_data, latency, _unsupported, _ambiguous = await updater._poll_charger()

    updater._reve_without_main.assert_awaited_once()
    assert latency == 0.2
    assert new_data["state"] == 2


async def test_a_main_that_answers_a_redirect_status_is_not_tried_as_reve(charger, monkeypatch):
    updater = charger.updater
    charger.main_error = aiohttp.ClientResponseError(
        SimpleNamespace(real_url="http://x"), (), status=399,
    )
    monkeypatch.setattr(updater, "_reve_without_main", AsyncMock(return_value=({}, 0.2)))

    with pytest.raises(aiohttp.ClientResponseError):
        await updater._poll_charger()

    updater._reve_without_main.assert_not_awaited()


async def test_a_known_reve_charger_answered_by_main_is_not_a_pre_r3_reply(charger, monkeypatch):
    updater = charger.updater
    updater._reve_seen = True
    charger.main = {"state": 2, "currentSet": 16, "pilot": 2}
    monkeypatch.setattr(updater, "_read_reve_measurements", AsyncMock(return_value=None))
    monkeypatch.setattr(updater._reve, "refresh_if_due", AsyncMock())

    await updater._poll_charger()

    assert updater._legacy_raw_main is None


async def test_a_modern_reply_keeps_no_raw_pre_r3_copy(charger):
    updater = charger.updater
    charger.main = {"state": 2, "currentSet": 16, "verFWMain": "GRM070A-R3.05.8"}

    await charger.poll()

    assert updater._legacy_raw_main is None
    updater._legacy_confirmed = True
    updater.async_update_listeners = Mock()
    updater._publish_refreshed_legacy_state((1, "0.01", None, False, False))
    updater.async_update_listeners.assert_not_called()


async def test_a_held_tariff_ends_when_its_time_is_reached(charger, monkeypatch):
    updater = charger.updater
    monkeypatch.setattr(
        common_network, "time", SimpleNamespace(monotonic=lambda: 1000.0, time=lambda: 1.7e9),
    )
    updater._legacy_confirmed = True
    updater._init_fw_retry_at = 5000.0  # no /init refresh meanwhile
    charger.main = {"state": 2, "currentSet": 16, "tarif": 432}
    updater.data = {"state": 2, "tarif": 432}
    updater._legacy_tariff_hold_until = 1000.0

    data = await updater._async_update_data()

    assert "tarif" not in data


async def test_a_held_tariff_is_kept_until_its_time_is_reached(charger, monkeypatch):
    updater = charger.updater
    monkeypatch.setattr(
        common_network, "time", SimpleNamespace(monotonic=lambda: 999.0, time=lambda: 1.7e9),
    )
    updater._legacy_confirmed = True
    updater._init_fw_retry_at = 5000.0
    charger.main = {"state": 2, "currentSet": 16, "tarif": 4}
    updater.data = {"state": 2, "tarif": 432}
    updater._legacy_tariff_hold_until = 1000.0

    data = await updater._async_update_data()

    assert data["tarif"] == 432



async def test_a_refresh_before_any_poll_has_nothing_to_republish():
    updater = _plain()
    updater.data = {"state": 2}
    updater._legacy_confirmed = True
    updater.async_update_listeners = Mock()

    updater._publish_refreshed_legacy_state((None, None, None, False, False))

    assert updater.data == {"state": 2}
    updater.async_update_listeners.assert_not_called()
