"""S1-05: a REVE charge that ends while GraphQL is down keeps its last measured summary."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from conftest import TEST_HOST
from custom_components.eveus import common_network as net
from custom_components.eveus import reve
from custom_components.eveus.session_history import create_last_session_sensors
from test_reve_firmware import _Charger, _reve_main


async def _finish(last_tick: int) -> tuple:
    charger = _Charger(_reve_main())
    charger.main.update(state=4, subState=0)
    charger.station.update(stationState=4, stationSubState=0)
    charger.station["session"].update(sessionTime=3601, sessionEnergy=3.25, sessionCost=14.04)
    now = 10000
    clock = SimpleNamespace(monotonic=lambda: now, time=lambda: 1800000000 + now)
    home = SimpleNamespace(loop=None, is_stopping=False)
    updater = net.EveusUpdater(TEST_HOST, "", "", home, model="16A")
    sensors = create_last_session_sensors(updater, 1)
    events = []

    def fire(name, data):
        if name == net.EVENT_CHARGING_FINISHED:
            events.append(data)
            for sensor in sensors:
                sensor._handle_finished_event(SimpleNamespace(data=data))

    home.bus = SimpleNamespace(async_fire=fire)
    with patch.object(net, "async_get_clientsession", return_value=charger), \
         patch.object(net, "time", clock), patch.object(reve, "time", clock), \
         patch.object(net, "async_call_later", lambda *args: (lambda: None)):
        await updater.async_refresh()
        assert updater.snapshot.session_energy_kwh == 3.25
        charger.graphql_status = 500
        for tick in [30, 60, 90, 120, 150, 180, 210, 240, 270, last_tick]:
            now = 10000 + tick
            await updater.async_refresh()
            assert updater.last_update_success
        now = 10331
        charger.main.update(state=2, subState=0)
        await updater.async_refresh()
        assert updater.snapshot.session_time_s is None
        now = 10400
        charger.graphql_status = 200
        charger.station.update(stationState=2, stationSubState=0)
        await updater.async_refresh()
        assert len(events) == 1 and events[0]["reason"] == "unplugged"
        return tuple(sensor.native_value for sensor in sensors)


@pytest.mark.parametrize("last_tick", [300, 301])
def test_a_charge_ending_in_a_long_graphql_outage_keeps_its_summary(last_tick: int) -> None:
    """At 301 s the fallback poll has no counters any more; the summary must
    still be the last measured one, not three unknowns."""
    assert asyncio.run(_finish(last_tick)) == (3.25, 14.04, 3601)
