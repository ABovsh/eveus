"""S1-06: a REVE limit edit whose enabled-flag read is overtaken by an unplug is refused."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from conftest import TEST_HOST, disable_state_writes
from custom_components.eveus import common_network as net
from custom_components.eveus.number import GLOBAL_LIMIT_NUMBERS, EveusSetpointNumber
from custom_components.eveus.reve import SESSION_LIMITS_QUERY
from test_reve_firmware import _Charger, _Response, _reve_main
from test_reve_graphql_writes import _inputs


async def _edit(unplug_first: bool) -> tuple[list, float]:
    ready, release = asyncio.Event(), asyncio.Event()

    class Delayed(_Response):
        async def __aenter__(self):
            ready.set()
            await release.wait()
            return self

    class Charger(_Charger):
        def post(self, url, **kwargs):
            response = super().post(url, **kwargs)
            if url.endswith("/graphql") and json.loads(kwargs["data"])["query"] == SESSION_LIMITS_QUERY:
                return Delayed(response.status, response._body)
            return response

    charger = Charger(_reve_main())
    charger.station.update(stationState=4, stationSubState=0)
    charger.station["session"]["energyLimit"] = 20000
    with patch.object(net, "async_get_clientsession", return_value=charger), \
         patch.object(net, "async_call_later", lambda *args: (lambda: None)):
        updater = net.EveusUpdater(TEST_HOST, "", "", SimpleNamespace(loop=None, is_stopping=False), model="16A")
        await updater.async_refresh()
        assert updater.snapshot.get("energyLimit") == 20
        description = next(d for d in GLOBAL_LIMIT_NUMBERS if d.command == "energyLimit")
        entity = EveusSetpointNumber(updater, description)
        disable_state_writes(entity)

        async def unplug():
            charger.station.update(stationState=2, stationSubState=0)
            charger.station["session"]["energyLimit"] = None
            await updater.async_refresh()
            assert updater.command_refusal("energyLimit") is not None

        task = asyncio.create_task(entity.async_set_native_value(12))
        await asyncio.wait_for(ready.wait(), 2)
        if unplug_first:
            await unplug()
        release.set()
        if unplug_first:
            with pytest.raises(HomeAssistantError):
                await task
        else:
            await task
            await unplug()
        return _inputs(charger), updater._reve.limit_values()["energyLimit"]


def test_an_edit_answered_before_the_unplug_is_written() -> None:
    assert asyncio.run(_edit(False)) == ([{"session": {"energyLimit": 12000}}], 12)


def test_an_edit_overtaken_by_an_unplug_is_not_written_or_kept() -> None:
    assert asyncio.run(_edit(True)) == ([], 20)
