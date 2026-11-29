"""Command queue: order, refusal reason and lost replies (audit F001, F009, F047, F050)."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.eveus import common_command
from custom_components.eveus.common_command import CommandManager
from test_command import _no_sleep, _Response, _Session, _Updater
from test_meter_baseline import _FakeStore, _updater as _meter_updater  # noqa: F401 (store fixture)
from test_meter_baseline import _store  # noqa: F401
from test_reve_firmware import _Charger, _classic_main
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


def _timing_out(charger: _Charger) -> None:
    real_post = charger.post

    def post(url: str, **kwargs: Any) -> Any:
        if url.endswith("/pageEvent"):
            charger.calls.append(("/pageEvent", kwargs.get("data")))
            raise asyncio.TimeoutError
        return real_post(url, **kwargs)

    charger.post = post


def _classic(monkeypatch, charger: _Charger, **main: Any):
    charger.main.update(main)
    updater = _meter_updater(monkeypatch, charger)
    refreshes: list[bool] = []
    monkeypatch.setattr(updater, "_schedule_post_command_refresh", lambda: refreshes.append(True))
    return updater, refreshes


def test_a_command_without_a_reply_still_schedules_the_rereads(monkeypatch) -> None:
    """F050: the charger may have applied a write whose reply was lost."""
    charger = _Charger(_classic_main())
    updater, refreshes = _classic(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    _timing_out(charger)

    assert asyncio.run(updater.send_command("currentSet", 10)) is False

    assert refreshes == [True]


def test_a_command_the_charger_refused_schedules_no_reread(monkeypatch) -> None:
    charger = _Charger(_classic_main())
    updater, refreshes = _classic(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    real_post = charger.post
    charger.post = lambda url, **kw: _Response(400, "") if url.endswith("/pageEvent") else real_post(url, **kw)

    assert asyncio.run(updater.send_command("currentSet", 10)) is False

    assert refreshes == []


def test_a_vetoed_command_schedules_no_reread(monkeypatch) -> None:
    charger = _Charger(_classic_main())
    updater, refreshes = _classic(monkeypatch, charger)
    asyncio.run(updater._async_update_data())

    assert asyncio.run(updater.send_command("currentSet", 10, preflight=lambda: False)) is False

    assert refreshes == []


def test_a_cancelled_command_schedules_the_rereads(monkeypatch) -> None:
    charger = _Charger(_classic_main())
    updater, refreshes = _classic(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    real_post = charger.post

    class _Hang:
        async def __aenter__(self):
            await _yield(3600)

        async def __aexit__(self, *exc):
            return None

    charger.post = lambda url, **kw: _Hang() if url.endswith("/pageEvent") else real_post(url, **kw)

    async def scenario() -> None:
        task = asyncio.create_task(updater.send_command("currentSet", 10))
        for _ in range(5):
            await _yield(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    assert refreshes == [True]


def test_a_counter_reset_without_a_reply_is_still_expected(monkeypatch) -> None:
    """F047: the reset may have happened; its first drop is believed at once."""
    monkeypatch.setattr(_FakeStore, "loaded", {"IEM1": 100, "IEM1_money": 20})
    charger = _Charger({**_classic_main(), "IEM1": 100, "IEM1_money": 20})
    updater, refreshes = _classic(monkeypatch, charger)
    asyncio.run(updater.async_load_meter_baseline())
    asyncio.run(updater._async_update_data())
    _timing_out(charger)

    assert asyncio.run(updater.send_command("rstEM1", 0, retry=False)) is False
    assert refreshes == [True]

    charger.main.update(IEM1=0, IEM1_money=0)
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.get("IEM1") == 0
    assert updater.snapshot.get("IEM1_money") == 0


def test_a_permanently_refused_counter_reset_is_not_expected(monkeypatch) -> None:
    monkeypatch.setattr(_FakeStore, "loaded", {"IEM1": 100, "IEM1_money": 20})
    charger = _Charger({**_classic_main(), "IEM1": 100, "IEM1_money": 20})
    updater, _ = _classic(monkeypatch, charger)
    asyncio.run(updater.async_load_meter_baseline())
    asyncio.run(updater._async_update_data())
    real_post = charger.post
    charger.post = lambda url, **kw: _Response(400, "") if url.endswith("/pageEvent") else real_post(url, **kw)

    assert asyncio.run(updater.send_command("rstEM1", 0, retry=False)) is False

    charger.main.update(IEM1=0, IEM1_money=0)
    asyncio.run(updater._async_update_data())
    assert updater.snapshot.get("IEM1") == 100


def test_a_command_cancelled_in_the_queue_reports_no_lost_reply(monkeypatch) -> None:
    """Review B4: a command cancelled before it got the lock sent nothing, so
    it must not pass on the previous command's lost reply (a counter reset
    expectation and re-reads for a write that never happened)."""
    manager = CommandManager(_Updater(_Session(_Response())))

    async def scenario() -> bool:
        manager._reply_lost = True  # the command before ended without a reply
        await manager._lock.acquire()  # another command holds the queue
        waiting = asyncio.ensure_future(manager.send_command("rstEM1", 1))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        manager._lock.release()
        return manager.reply_lost

    assert asyncio.run(scenario()) is False


def test_review_r2_a_command_cancelled_in_the_spacing_pause_reports_no_lost_reply() -> None:
    """The 1 s pause between commands comes before the request: a command
    cancelled there sent nothing either."""
    import time

    manager = CommandManager(_Updater(_Session(_Response())))

    async def scenario() -> bool:
        manager._reply_lost = True
        manager._last_command_time = time.monotonic()  # spacing pause applies
        waiting = asyncio.ensure_future(manager.send_command("rstEM1", 1))
        await asyncio.sleep(0.05)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        return manager.reply_lost

    assert asyncio.run(scenario()) is False
