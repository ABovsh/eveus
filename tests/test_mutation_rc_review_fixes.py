"""Mutation-kill tests for the code added by the post-4.34.0 rc review fixes."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from test_command import _Response, _Session, _Updater
from test_reve_graphql_writes import _known
from test_soc_limit import _calc, _make, _updater
from test_soc_limit_switch import _make as _make_switch

from conftest import SnapshotBackedMock
from custom_components.eveus import common_command, common_network, reve, sensor_definitions
from custom_components.eveus.common_command import REVE_REFUSED, CommandManager
from custom_components.eveus.number import EveusInitialSocNumber, EveusSetpointNumber
from custom_components.eveus.ev_sensors import CachedSOCCalculator

# -- session figures carried into the finish sample ---------------------------


@pytest.mark.parametrize(("key", "kind", "maximum"), common_network._SESSION_FIGURES)
def test_a_missing_session_figure_comes_from_the_previous_charging_poll(key, kind, maximum):
    current = {"state": 4}
    assert common_network._carry_session_figures({key: 7}, current) == {"state": 4, key: 7}


@pytest.mark.parametrize(("key", "kind", "maximum"), common_network._SESSION_FIGURES)
def test_a_valid_current_session_figure_is_not_replaced(key, kind, maximum):
    current = {key: 3}
    assert common_network._carry_session_figures({key: 7}, current) is current


@pytest.mark.parametrize(("key", "kind", "maximum"), common_network._SESSION_FIGURES)
def test_an_unusable_previous_session_figure_is_not_carried(key, kind, maximum):
    current: dict[str, Any] = {}
    assert common_network._carry_session_figures({key: "junk"}, current) is current


def test_an_integer_session_figure_is_read_as_its_declared_kind():
    for key, kind, _maximum in common_network._SESSION_FIGURES:
        if kind is int:
            assert common_network._carry_session_figures({key: 7.5}, {}) == {}


# -- last-session read bookkeeping --------------------------------------------


def test_a_fresh_updater_has_no_pending_saves_or_session_reads(monkeypatch):
    _charger, updater = _known(monkeypatch)
    fresh = common_network.EveusUpdater("10.0.0.51", "u", "p", MagicMock(loop=None))  # NOSONAR(python:S1313) - RFC 1918 test fixture
    assert fresh._meter_reset_saving is None
    assert fresh._limits_save_pending is False
    assert fresh._last_session_reads == 0
    assert fresh._last_session_empty is False


def test_every_completed_session_read_is_counted(monkeypatch):
    _charger, updater = _known(monkeypatch)
    updater._reve.read_last_session = AsyncMock(return_value=None)
    for expected in (1, 2, 3):
        asyncio.run(updater.async_read_last_session())
        assert updater._last_session_reads == expected


# -- SOC controller listeners and unload --------------------------------------


@pytest.mark.parametrize("kind", ["master_write", "clock_gap"])
def test_a_listener_is_removed_only_by_its_own_handle(kind):
    ctrl, _, _ = _make(_calc(), _updater())
    attribute = f"_{kind}_listener"
    listen = getattr(ctrl, f"listen_for_{kind}")
    first, second = MagicMock(), MagicMock()
    remove_first = listen(first)
    remove_second = listen(second)
    remove_first()
    assert getattr(ctrl, attribute) is second
    remove_second()
    assert getattr(ctrl, attribute) is None


def test_shutdown_drops_listeners_and_the_pending_suspend_write():
    ctrl, _, _ = _make(_calc(), _updater())
    ctrl.listen_for_master_write(MagicMock())
    ctrl.listen_for_clock_gap(MagicMock())
    ctrl._suspend_write_accepted = True
    ctrl._suspend_write_poll = 5
    asyncio.run(ctrl.async_shutdown())
    assert ctrl._master_write_listener is None
    assert ctrl._clock_gap_listener is None
    assert ctrl._suspend_write_accepted is False
    assert ctrl._suspend_write_poll is None


# -- SOC switch and the master "disable limits" -------------------------------


def test_an_accepted_master_write_before_any_reading_switches_the_limit_off():
    switch, controller = _make_switch()
    asyncio.run(switch.async_turn_on())
    switch._was_suspended = None
    switch._on_master_write(True)
    assert switch.is_on is False
    controller.set_enabled.assert_called_with(False)


def test_a_first_master_reading_only_records_the_state():
    switch, _ = _make_switch()
    asyncio.run(switch.async_turn_on())
    switch._was_suspended = None
    assert switch._note_suspended(True) is False
    assert switch.is_on is True


def test_an_accepted_write_over_a_master_already_on_is_not_an_edge():
    switch, _ = _make_switch()
    asyncio.run(switch.async_turn_on())
    switch._was_suspended = True
    switch._on_master_write(True)
    assert switch.is_on is True


# -- numbers ------------------------------------------------------------------


def test_forgetting_the_seed_clears_both_flags():
    updater = SnapshotBackedMock()
    updater.config_entry = MagicMock()
    entity = EveusInitialSocNumber(updater, CachedSOCCalculator(), seed=20)
    entity._session_seeded = True
    entity._seed_warned = True
    entity._forget_seed()
    assert entity._session_seeded is False
    assert entity._seed_warned is False


def test_a_stale_setpoint_write_names_the_value_that_was_not_sent():
    seen: dict[str, Any] = {}

    async def pinned(**kwargs: Any) -> None:
        seen.update(kwargs)

    token = object()
    entity = SimpleNamespace(
        _legacy_firmware=False,
        _pre_send_refresh=lambda: None,
        native_min_value=6,
        _attr_native_min_value=6,
        _attr_native_max_value=32,
        _write_scale=lambda: 1,
        _encode_write=lambda value, scale: int(value),
        _display_precision=None,
        native_max_value=32,
        _write_label=lambda value=None: f"label<{value}>",
        _send_pinned_command=pinned,
        _latest_write=token,
        _clamp_value=lambda value: value,
    )
    method = EveusSetpointNumber._send_latest_write
    import inspect

    params = list(inspect.signature(method).parameters)[1:]
    values = {"token": token, "value": 12, "clamped": 12, "raw": 12}
    asyncio.run(method(entity, *[values[name] for name in params]))
    assert seen["stale_message"] == (
        "label<12> not sent: the charger's firmware or maximum changed while it waited. Try again."
    )


# -- REVE ---------------------------------------------------------------------


def test_a_fresh_manual_mode_owes_no_age_check():
    manual = reve.ManualMode()
    assert manual._restore_age_pending is False
    assert manual._gap_age_pending is False
    assert manual._unplugged is False


def test_an_unplug_settles_both_age_checks():
    manual = reve.ManualMode()
    manual._restore_age_pending = manual._gap_age_pending = True
    manual.observe({"state": 2})
    assert manual._unplugged is True
    assert manual._restore_age_pending is False
    assert manual._gap_age_pending is False


def test_a_measured_session_clock_settles_both_age_checks():
    manual = reve.ManualMode()
    manual._restore_age_pending = manual._gap_age_pending = True
    manual.observe({"state": 4, "sessionTime": 100})
    assert manual._restore_age_pending is False
    assert manual._gap_age_pending is False


def test_the_stations_own_off_settles_a_restored_age_check():
    manual = reve.ManualMode()
    manual._restore_age_pending = True
    manual.report(False)
    manual._restore_age_pending = True
    manual.observe({"state": 4}, session_measured=False)
    assert manual._restore_age_pending is False


def _stop_api(command: Any, *, held: bool):
    api = reve.ReveApi(MagicMock())
    api._one_charge_held = held
    if isinstance(command, Exception):
        api._fetch_charging_command = AsyncMock(side_effect=command)
    else:
        api._fetch_charging_command = AsyncMock(return_value=command)
    api._write_charging_command = AsyncMock()
    return api


@pytest.mark.parametrize(
    ("command", "held", "kept"),
    [
        (reve._COMMAND_STOP, True, True),
        (reve._COMMAND_STOP, False, False),
        (reve._COMMAND_START, True, False),
        (reve._COMMAND_CHARGE_NOW, False, True),
        (aiohttp.ClientError(), True, False),
    ],
)
def test_a_stop_keeps_one_charge_only_where_it_is_verified(command, held, kept):
    api = _stop_api(command, held=held)
    asyncio.run(api.set_stop(1))
    api._write_charging_command.assert_awaited_once_with(reve._COMMAND_STOP, one_charge_held=kept)


# -- Session Cost window ------------------------------------------------------


def _cost_sensor():
    spec = next(s for s in sensor_definitions.get_sensor_specifications() if s.key == "session_cost")
    updater = SnapshotBackedMock()
    updater.config_entry = MagicMock()
    return sensor_definitions.create_sensor(spec, updater)


def _restore(sensor, clock: Any, monkeypatch) -> None:
    monkeypatch.setattr(
        sensor_definitions.OptimizedEveusSensor, "_async_restore_state", AsyncMock()
    )
    extra = SimpleNamespace(as_dict=lambda: {"session_time": clock, "session_time_at": 50.0})
    sensor.async_get_last_extra_data = AsyncMock(return_value=extra)
    asyncio.run(sensor._async_restore_state(SimpleNamespace(state="1.5", attributes={})))


@pytest.mark.parametrize("clock", [0, 1, sensor_definitions.MAX_SESSION_TIME_SECONDS])
def test_a_saved_session_clock_is_restored_at_both_bounds(clock, monkeypatch):
    sensor = _cost_sensor()
    _restore(sensor, clock, monkeypatch)
    assert sensor._meter_clock == clock
    assert sensor._meter_clock_at == 50.0


def test_the_saved_state_is_handed_to_the_base_restore(monkeypatch):
    sensor = _cost_sensor()
    base = AsyncMock()
    monkeypatch.setattr(sensor_definitions.OptimizedEveusSensor, "_async_restore_state", base)
    sensor.async_get_last_extra_data = AsyncMock(return_value=None)
    state = SimpleNamespace(state="1.5", attributes={})
    asyncio.run(sensor._async_restore_state(state))
    base.assert_awaited_once_with(state)


def test_only_session_cost_restores_a_session_clock(monkeypatch):
    sensor = _cost_sensor()
    sensor._spec = SimpleNamespace(key="counter_a_cost")
    _restore(sensor, 100, monkeypatch)
    assert sensor._meter_clock is None


@pytest.mark.parametrize(
    ("base_changed", "same_instant", "expected"),
    [(False, False, True), (False, True, False), (True, True, True)],
)
def test_a_window_restart_reports_a_change_when_last_reset_moves(
    base_changed, same_instant, expected, monkeypatch
):
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    sensor = _cost_sensor()
    monkeypatch.setattr(
        sensor_definitions.OptimizedEveusSensor, "_update_native_value", lambda self: base_changed
    )
    monkeypatch.setattr(sensor_definitions.dt_util, "utcnow", lambda: now)
    sensor._note_meter_clock = lambda clock, at: True
    sensor._attr_native_value = 5.0
    sensor._attr_last_reset = now if same_instant else datetime(2026, 11, 1, tzinfo=timezone.utc)
    assert sensor._update_native_value() is expected
    assert sensor._clock_restarted is False


# -- command manager ----------------------------------------------------------


def test_a_command_before_firmware_identification_reports_why():
    updater = _Updater(_Session(_Response()))
    updater.write_profile_pending = True
    updater.command_refusal = lambda command: f"not yet: {command}"
    manager = CommandManager(updater)
    assert asyncio.run(manager.send_command("currentSet", 8)) is False
    assert manager._last_failure == REVE_REFUSED
    assert manager.last_refusal == "not yet: currentSet"


@pytest.mark.parametrize(("result", "lost"), [(False, False), (True, False)])
def test_an_unguarded_boolean_result_is_settled(result, lost):
    manager = CommandManager(_Updater(_Session(_Response())))
    manager._post_command = AsyncMock(return_value=result)
    assert asyncio.run(manager.send_command("currentSet", 8)) is result
    assert manager.reply_lost is lost


@pytest.mark.parametrize(("result", "lost"), [(False, True), (True, False)])
def test_a_guarded_reve_stop_is_settled_only_by_success(result, lost):
    updater = _Updater(_Session(_Response()))
    updater.firmware_family = common_command.FAMILY_REVE
    manager = CommandManager(updater)

    async def post(command, value, extra=None, *, preflight):
        assert preflight() is True
        return result

    manager._post_command = post
    sent = manager.send_command(common_command.STOP_COMMAND, 1, preflight=lambda: True)
    assert asyncio.run(sent) is result
    assert manager.reply_lost is lost


def test_a_refused_graphql_follow_up_returns_false():
    updater = _Updater(_Session(_Response()))

    async def write(value):
        return False

    updater.reve_command_route = lambda command: write
    manager = CommandManager(updater)
    assert asyncio.run(manager._post_command("currentSet", 8)) is False


def test_the_page_event_carries_the_chargers_credentials(monkeypatch):
    updater = _Updater(_Session(_Response()))
    auth = object()
    monkeypatch.setattr(type(updater), "basic_auth", property(lambda self: auth))
    post = AsyncMock()
    monkeypatch.setattr(common_command, "post_page_event", post)
    asyncio.run(CommandManager(updater)._post_command("currentSet", 8))
    assert post.await_args.kwargs["auth"] is auth
