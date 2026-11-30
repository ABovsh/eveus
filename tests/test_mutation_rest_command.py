"""Mutation-kill tests for the command manager's reply bookkeeping and the pinned write."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import aiohttp
import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from test_command import _no_sleep, _Response, _Session, _Updater
from test_control_entities import _stop_charging_switch

from conftest import EveusTestUpdater, disable_state_writes
from custom_components.eveus import common_command
from custom_components.eveus.common_command import REVE_REFUSED, CommandManager
from custom_components.eveus.control_base import command_failure
from custom_components.eveus.reve import ReveCommandUnsupported


def _manager() -> CommandManager:
    return CommandManager(_Updater(_Session(_Response())))


def _post_raising(manager: CommandManager, error: Exception) -> None:
    async def post(command, value, extra=None):
        raise error

    manager._post_command = post


def _http_error(status: int) -> aiohttp.ClientResponseError:
    return aiohttp.ClientResponseError(request_info=None, history=(), status=status)


def test_a_fresh_manager_reports_no_refusal_and_no_lost_reply() -> None:
    manager = _manager()
    assert manager.last_refusal is None
    assert manager.reply_lost is False


def test_a_command_vetoed_before_the_wire_reports_no_lost_reply() -> None:
    manager = _manager()
    assert asyncio.run(manager.send_command("currentSet", 8, preflight=lambda: False)) is False
    assert manager.reply_lost is False


def test_a_later_command_clears_the_earlier_refusal_reason() -> None:
    updater = _Updater(_Session(_Response()))
    updater.command_refusal = lambda command: "window closed"
    manager = CommandManager(updater)
    _post_raising(manager, ReveCommandUnsupported("limit"))
    assert asyncio.run(manager.send_command("energyLimitS", 1)) is False
    assert manager.last_refusal == "window closed"

    async def ok(command, value, extra=None):
        return True

    manager._post_command = ok
    assert asyncio.run(manager.send_command("currentSet", 8)) is True
    assert manager.last_refusal is None


def test_a_refusal_reason_is_kept_when_the_updater_names_one() -> None:
    updater = _Updater(_Session(_Response()))
    updater.command_refusal = lambda command: f"{command} is closed"
    manager = CommandManager(updater)
    _post_raising(manager, ReveCommandUnsupported("limit"))
    assert asyncio.run(manager.send_command("energyLimitS", 1)) is False
    assert manager.last_failure == REVE_REFUSED
    assert manager.last_refusal == "energyLimitS is closed"


def test_a_refused_write_on_an_updater_without_refusal_rules_does_not_crash() -> None:
    # The plain updater double has no ``command_refusal`` at all.
    manager = _manager()
    _post_raising(manager, ReveCommandUnsupported("limit"))
    assert asyncio.run(manager.send_command("energyLimitS", 1)) is False
    assert manager.last_failure is None
    assert manager.last_refusal is None
    assert manager.consecutive_failures == 1


def test_an_updater_whose_refusal_rule_gives_no_reason_leaves_the_failure_plain() -> None:
    updater = _Updater(_Session(_Response()))
    updater.command_refusal = lambda command: None
    manager = CommandManager(updater)
    _post_raising(manager, ReveCommandUnsupported("limit"))
    assert asyncio.run(manager.send_command("energyLimitS", 1)) is False
    assert manager.last_failure is None
    assert manager.last_refusal is None


def test_a_follow_up_that_succeeds_clears_the_failure_count() -> None:
    manager = _manager()
    manager._consecutive_failures = 3
    ran = []

    async def follow_up() -> None:
        ran.append(True)

    async def post(command, value, extra=None):
        return follow_up

    manager._post_command = post
    assert asyncio.run(manager.send_command("chargingManualControl", 1)) is True
    assert ran == [True]
    assert manager.consecutive_failures == 0
    assert manager.reply_lost is False
    assert manager.last_failure is None


def test_a_rejected_login_is_a_reply_not_a_lost_one() -> None:
    manager = _manager()
    _post_raising(manager, _http_error(401))
    with pytest.raises(ConfigEntryAuthFailed):
        asyncio.run(manager.send_command("currentSet", 8))
    assert manager.reply_lost is False
    assert manager.consecutive_failures == 1


def test_a_permanent_http_error_is_a_reply_not_a_lost_one() -> None:
    manager = _manager()
    _post_raising(manager, _http_error(400))
    assert asyncio.run(manager.send_command("currentSet", 8)) is False
    assert manager.reply_lost is False
    assert manager.consecutive_failures == 1


def test_a_transient_http_error_to_the_end_of_the_retries_is_a_lost_reply(monkeypatch) -> None:
    monkeypatch.setattr(common_command.asyncio, "sleep", _no_sleep)
    manager = _manager()
    _post_raising(manager, _http_error(503))
    assert asyncio.run(manager.send_command("currentSet", 8)) is False
    assert manager.reply_lost is True


def test_a_write_the_charger_has_no_reply_for_is_a_lost_reply(monkeypatch) -> None:
    monkeypatch.setattr(common_command.asyncio, "sleep", _no_sleep)
    manager = _manager()
    _post_raising(manager, asyncio.TimeoutError())
    assert asyncio.run(manager.send_command("currentSet", 8)) is False
    assert manager.reply_lost is True


def test_the_partial_release_message_names_the_manual_mode_exit() -> None:
    from custom_components.eveus.common_command import REVE_RELEASE_PARTIAL

    error = command_failure(SimpleNamespace(last_command_failure=REVE_RELEASE_PARTIAL), "rejected")
    assert str(error) == (
        "The charger released Stop or One Charge. "
        "Could not confirm exit from REVE manual mode."
    )


def test_a_write_the_charger_would_ignore_is_refused_with_its_reason_before_sending() -> None:
    updater = EveusTestUpdater({"evseEnabled": 0})
    asked: list[str] = []

    def refusal(command: str) -> str | None:
        asked.append(command)
        return "Limits cannot be changed while charging" if command == "evseEnabled" else None

    updater.command_refusal = refusal
    entity = _stop_charging_switch(updater)
    with pytest.raises(HomeAssistantError, match="Limits cannot be changed while charging"):
        asyncio.run(entity.async_turn_on())
    assert asked == ["evseEnabled"]
    assert updater.commands == []


def test_a_write_without_a_refusal_reason_is_sent() -> None:
    updater = EveusTestUpdater({"evseEnabled": 0})
    updater.command_refusal = lambda command: None
    entity = _stop_charging_switch(updater)
    disable_state_writes(entity)
    asyncio.run(entity.async_turn_on())
    assert updater.commands == [("evseEnabled", 1)]
