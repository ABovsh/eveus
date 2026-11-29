"""Command queue: order, refusal reason and lost replies (audit F001, F009, F047, F050)."""
from __future__ import annotations

import asyncio
import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.eveus import common_command
from custom_components.eveus.common_command import CommandManager
from test_command import _no_sleep, _Response, _Session, _Updater
from test_meter_baseline import _FakeStore, _updater as _meter_updater  # noqa: F401 (store fixture)
from test_meter_baseline import _store  # noqa: F401
from test_reve_graphql_writes import _known_charging, _switches

# The updater helpers replace the shared ``asyncio.sleep``; keep the real one to yield.
_yield = asyncio.sleep


def test_queued_commands_reach_the_wire_in_the_order_they_were_given(monkeypatch) -> None:
    """F001: a later Stop on must never be overtaken by an earlier Stop off."""
    session = _Session(_Response())
    manager = CommandManager(_Updater(session))
    monkeypatch.setattr(common_command.asyncio, "sleep", _no_sleep)

    async def scenario() -> None:
        await manager._lock.acquire()
        tasks = [
            asyncio.create_task(manager.send_command("currentSet", 8)),
            asyncio.create_task(manager.send_command("evseEnabled", 0)),
            asyncio.create_task(manager.send_command("evseEnabled", 1)),
        ]
        for _ in range(5):
            await _yield(0)
        manager._lock.release()
        await asyncio.gather(*tasks)

    asyncio.run(scenario())

    assert [call["data"] for call in session.calls] == [
        "pageevent=currentSet&currentSet=8",
        "pageevent=evseEnabled&evseEnabled=0",
        "pageevent=evseEnabled&evseEnabled=1",
    ]


def test_a_limit_window_closed_while_the_write_waited_keeps_its_reason(monkeypatch) -> None:
    """F009: not the generic "did not accept" when REVE's limit window closed in the queue."""
    charger, updater = _known_charging(monkeypatch)
    switch = next(e for e in _switches(updater) if e._command == "energyLimitS")
    monkeypatch.setattr(switch, "async_write_ha_state", lambda: None, raising=False)

    async def scenario() -> None:
        lock = updater._command_manager._lock
        await lock.acquire()
        task = asyncio.create_task(switch.async_turn_on())
        while not lock._waiters:
            await _yield(0)
        # The car stopped charging while the write waited.
        charger.station["stationState"] = 2
        await updater._async_update_data()
        lock.release()
        with pytest.raises(HomeAssistantError) as caught:
            await task
        assert "only while the car is charging" in str(caught.value)
        assert "did not accept" not in str(caught.value)

    asyncio.run(scenario())
    assert not any(path == "/graphql" and body["query"].lstrip().startswith("mutation") for path, body in charger.calls)
