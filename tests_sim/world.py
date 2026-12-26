"""Virtual time, and Home Assistant lives around one charger.

The real integration runs in a real Home Assistant. Only HTTP is replaced, by a
charger from ``chargers.py`` that keeps its own truth. The event loop jumps to
its next timer whenever nothing else can run, so the integration's own cadence,
retries and timeouts all happen, and a day takes about a second.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import sys
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import CoreState, callback
from homeassistant.helpers import (
    area_registry,
    category_registry,
    device_registry,
    entity,
    entity_registry,
    event,
    floor_registry,
    issue_registry,
    label_registry,
    restore_state,
)
from homeassistant.helpers.entity_component import DATA_INSTANCES
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_test_home_assistant,
    mock_storage,
)

HOST = "192.0.2.10"
ENTRY_ID = "sim"
PREFIX = "eveus_ev_charger_"
CAR_SENSOR = "sensor.car_battery"
START = 1_800_000_000.0
_REGISTRIES = (
    area_registry,
    category_registry,
    device_registry,
    entity_registry,
    floor_registry,
    issue_registry,
    label_registry,
)
_SERVICES = {
    "number": ("set_value", "value"),
    "select": ("select_option", "option"),
    "time": ("set_value", "time"),
}
EVENTS = (
    "charging_started",
    "charging_finished",
    "car_connected",
    "car_disconnected",
    "error",
    "soc_limit_reached",
)


class Clock:
    """The one clock: Home Assistant, the integration and the charger read it."""

    def __init__(self, start: float = START) -> None:
        self.start, self.offset = start, 0.0

    def monotonic(self) -> float:
        return 1000.0 + self.offset

    def time(self) -> float:
        return self.start + self.offset

    @property
    def minutes(self) -> float:
        return round(self.offset / 60, 1)


class VirtualLoop(asyncio.SelectorEventLoop):
    """Jumps to the next timer when idle, but waits for real executor jobs."""

    def __init__(self, clock: Clock) -> None:
        self._clock, self._jobs = clock, 0
        super().__init__()
        real_select = self._selector.select

        def select(timeout: float | None = None):
            if timeout is not None and timeout <= 0:
                return real_select(timeout)
            if self._jobs or timeout is None:
                return real_select(0.05)
            events = real_select(0)
            if not events:
                clock.offset += timeout
            return events

        self._selector.select = select

    def time(self) -> float:
        return self._clock.monotonic()

    def run_in_executor(self, executor, func, *args):
        self._jobs += 1
        future = super().run_in_executor(executor, func, *args)
        future.add_done_callback(self._job_done)
        return future

    def _job_done(self, _future) -> None:
        self._jobs -= 1


class LogRecorder(logging.Handler):
    """Everything the integration logs at warning or above, and every error."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.rows: list[tuple[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.levelno >= logging.ERROR or "eveus" in record.name:
            text = record.getMessage()
            if record.exc_info:
                text += f" | {record.exc_info[1]!r}"
            self.rows.append((record.levelname, text))


class World:
    """One charger, one config entry, any number of Home Assistant lives."""

    def __init__(self, charger, clock: Clock, *, data: dict, car: bool) -> None:
        self.charger, self.clock = charger, clock
        self.data, self.options, self.car = data, {}, car
        self.car_reading: float | None = None
        self.store: dict[str, Any] = {}
        self.hass = self.entry = self._context = None
        self.log = LogRecorder()
        self.events: list[tuple[float, str, dict]] = []
        self.changes: list[tuple[float, str, Any]] = []

    # -- Home Assistant lives

    async def start(self) -> None:
        self._context = async_test_home_assistant(
            load_registries=False, initial_state=CoreState.not_running
        )
        hass = self.hass = await self._context.__aenter__()
        for registry in _REGISTRIES:
            await registry.async_load(hass)
        await restore_state.async_load(hass)
        hass.data[bootstrap.DATA_REGISTRIES_LOADED] = None
        await hass.config.async_set_time_zone("Europe/Kyiv")
        hass.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
        self._replace_http()
        for name in EVENTS:
            hass.bus.async_listen(f"eveus_{name}", self._on_event)
        hass.bus.async_listen("state_changed", self._on_change)
        self.publish_car()
        self.entry = MockConfigEntry(
            domain="eveus", unique_id=HOST, entry_id=ENTRY_ID, title="Eveus",
            data=self.data, options=self.options, version=1,
        )
        self.entry.add_to_hass(hass)
        await hass.config_entries.async_setup(ENTRY_ID)
        hass.set_state(CoreState.running)
        hass.bus.async_fire("homeassistant_start")
        hass.bus.async_fire("homeassistant_started")
        await asyncio.sleep(1)

    async def stop(self, *, crash: bool = False) -> None:
        """End this life; a crash keeps only what storage already held."""
        saved = copy.deepcopy(self.store) if crash else None
        self.data, self.options = dict(self.entry.data), dict(self.entry.options)
        await self.hass.async_stop(force=True)
        await self._context.__aexit__(None, None, None)
        if saved is not None:
            self.store.clear()
            self.store.update(saved)
        self.hass = None
        # A process that ended keeps no timers and no tasks.
        loop = asyncio.get_running_loop()
        for handle in list(loop._scheduled):
            handle.cancel()
        for task in asyncio.all_tasks():
            if task is not asyncio.current_task():
                task.cancel()
        await asyncio.sleep(0)

    async def reload(self) -> None:
        assert await self.hass.config_entries.async_reload(ENTRY_ID), self.entry.reason

    def _replace_http(self) -> None:
        for name, module in list(sys.modules.items()):
            if name.startswith("custom_components.eveus") and hasattr(
                module, "async_get_clientsession"
            ):
                module.async_get_clientsession = lambda *_a, **_k: self.charger

    @callback
    def _on_event(self, heard) -> None:
        name = heard.event_type.removeprefix("eveus_")
        self.events.append((self.clock.monotonic(), name, dict(heard.data)))

    @callback
    def _on_change(self, heard) -> None:
        entity_id = heard.data["entity_id"]
        if PREFIX in entity_id:
            self.changes.append(
                (self.clock.monotonic(), entity_id, heard.data["new_state"])
            )

    # -- time

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        self.charger.tick()

    # -- what a person sees and does

    def publish_car(self, **details: Any) -> None:
        """Hand Home Assistant the car's battery sensor as it reads now."""
        if not self.car or self.hass is None:
            return
        value = "unavailable" if self.car_reading is None else str(self.car_reading)
        self.hass.states.async_set(
            CAR_SENSOR, value, {"unit_of_measurement": "%", "device_class": "battery", **details}
        )

    @property
    def loaded(self) -> bool:
        return self.hass is not None and self.entry.state is ConfigEntryState.LOADED

    def entities(self) -> dict[str, Any]:
        """Every entity of the charger by its short name."""
        if self.hass is None:
            return {}
        return {
            state.entity_id.split(PREFIX, 1)[1]: state
            for state in self.hass.states.async_all()
            if PREFIX in state.entity_id
        }

    def ask(self, what: str) -> Any:
        """What the integration answers a dashboard card over the WebSocket."""
        answers = []
        everything = SimpleNamespace(access_all_entities=lambda _policy: True)
        connection = SimpleNamespace(
            user=SimpleNamespace(permissions=everything, is_admin=True),
            send_result=lambda _id, result: answers.append(result),
            send_error=lambda *_error: answers.append(None),
        )
        handler = getattr(sys.modules["custom_components.eveus"], f"_ws_{what}")
        handler(self.hass, connection, {"id": 1, "type": f"eveus/{what}"})
        return answers[0]

    def show_in(self, name: str, unit: str) -> None:
        """Choose another unit for a sensor in its Home Assistant settings."""
        entity_registry.async_get(self.hass).async_update_entity_options(
            self.entities()[name].entity_id, "sensor", {"unit_of_measurement": unit}
        )

    def value(self, name: str) -> str | None:
        state = self.entities().get(name)
        return None if state is None else state.state

    async def call(self, name: str, value: Any = None) -> str | None:
        """Use a control as a person would; the refusal text, or None."""
        state = self.entities().get(name)
        if state is None or state.state == "unavailable":
            return "unavailable"
        entity = self.hass.data[DATA_INSTANCES][state.domain].get_entity(state.entity_id)
        if not entity.available:
            # Home Assistant skips it without a word, seconds before it shows.
            return "unavailable"
        if state.domain == "switch":
            service, data = "turn_on" if value else "turn_off", {}
        elif state.domain == "button":
            service, data = "press", {}
        else:
            service, key = _SERVICES[state.domain]
            data = {key: value}
        try:
            await self.hass.services.async_call(
                state.domain, service, {"entity_id": state.entity_id, **data}, blocking=True
            )
        except Exception as err:  # noqa: BLE001 - every refusal is an answer
            return repr(err)
        return None


@contextlib.contextmanager
def virtual_time(clock: Clock):
    """Every clock Home Assistant and the integration read, private copies included."""

    def utcnow() -> datetime:
        return datetime.fromtimestamp(clock.time(), UTC)

    def now(zone=None) -> datetime:
        return datetime.fromtimestamp(clock.time(), zone or dt_util.get_default_time_zone())

    places = [
        (time, "time", clock.time), (time, "monotonic", clock.monotonic),
        (dt_util, "utcnow", utcnow), (dt_util, "now", now),
        (entity, "timer", clock.time),
        (event, "time_tracker_utcnow", utcnow), (event, "time_tracker_timestamp", clock.time),
    ]
    real = [(place, name, getattr(place, name)) for place, name, _ in places]
    for place, name, virtual in places:
        setattr(place, name, virtual)
    try:
        yield
    finally:
        for place, name, value in real:
            setattr(place, name, value)


def run_world(scenario, make_charger, **world_options):
    """Run ``await scenario(world)`` in virtual time and return its result."""
    clock = Clock()
    loop = VirtualLoop(clock)
    asyncio.set_event_loop(loop)
    world = World(make_charger(clock), clock, **world_options)
    root, level = logging.getLogger(), logging.getLogger().level
    root.addHandler(world.log)
    root.setLevel(logging.WARNING)

    async def main():
        with mock_storage(world.store):
            try:
                return await scenario(world)
            finally:
                if world.hass is not None:
                    with contextlib.suppress(Exception):
                        await world.stop()

    try:
        with virtual_time(clock):
            return loop.run_until_complete(main())
    finally:
        root.removeHandler(world.log)
        root.setLevel(level)
        for task in asyncio.all_tasks(loop):
            task.cancel()
        with contextlib.suppress(Exception):
            loop.run_until_complete(asyncio.sleep(0))
        loop.close()
        asyncio.set_event_loop(None)
