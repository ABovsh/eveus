"""A charger that boots with its lifetime meters at 0 must not be believed on
the first poll after Home Assistant started, either.

``MeterGuard`` holds a dip only against a reading it has already accepted, and
that memory lived in the updater: a restart or reload of the entry (the charger
is usually switched off by then) began without it, so the first poll after the
charger came up could be the zero poll, and the zero became the baseline.
Home Assistant's statistics then counted the lifetime again, as on 2026-10-23.
The last accepted readings are therefore kept in storage.
"""
from __future__ import annotations

import asyncio
import math
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.eveus import common_network
from custom_components.eveus.common_network import EveusUpdater
from custom_components.eveus.meter_guard import METER_SAVE_INTERVAL_SECONDS, MeterGuard
from test_reve_firmware import TEST_HOST, TEST_PASSWORD, TEST_USERNAME, _Charger, _classic_main, _Hass, _no_sleep

_SAVED = {"totalEnergy": 5440.86, "IEM1": 49.16, "IEM2": 3845.51, "IEM1_money": 120.5, "IEM2_money": 12983.09}


class _FakeStore:
    """Home Assistant's ``Store``: what ``async_load`` hands back, and what a
    delayed save would write."""

    loaded: Any = None
    instances: list["_FakeStore"] = []

    def __init__(self, hass: Any, version: int, key: str) -> None:
        self.hass, self.version, self.key = hass, version, key
        self.saves: list[dict[str, Any]] = []
        self.removed = False
        _FakeStore.instances.append(self)

    async def async_load(self) -> Any:
        return _FakeStore.loaded

    def async_delay_save(self, data_func: Any, delay: float = 0) -> None:
        record = data_func()
        if "awaited" in record:
            assert delay == 0, "a crash may follow the button at once"
        else:
            assert delay > 0, "a delayed save needs a delay"
        self.saves.append(record)

    async def async_save(self, data: Any) -> None:
        self.saves.append(dict(data))

    async def async_remove(self) -> None:
        self.removed = True


@pytest.fixture(autouse=True)
def _store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_FakeStore, "loaded", None)
    monkeypatch.setattr(_FakeStore, "instances", [])
    monkeypatch.setattr(common_network, "Store", _FakeStore)


def _updater(monkeypatch: pytest.MonkeyPatch, charger: _Charger) -> EveusUpdater:
    monkeypatch.setattr(common_network, "async_get_clientsession", lambda hass: charger)
    monkeypatch.setattr("custom_components.eveus.common_command.asyncio.sleep", _no_sleep)
    entry = SimpleNamespace(entry_id="entry-1", async_on_unload=lambda callback: None)
    return EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, _Hass(), config_entry=entry)


def _boot_zero() -> dict[str, Any]:
    return {**_classic_main(), **{key: 0 for key in _SAVED}}


def test_the_first_poll_after_a_restart_shows_neither_zeros_nor_older_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_FakeStore, "loaded", dict(_SAVED))
    updater = _updater(monkeypatch, _Charger(_boot_zero()))
    asyncio.run(updater.async_load_meter_baseline())

    asyncio.run(updater._async_update_data())

    # A crash can leave readings older than the last one recorded, so they are
    # only compared with, not shown.
    for key, value in _SAVED.items():
        assert updater.snapshot.get(key) is None, key
        assert updater._meter_guard.baseline()[key] == value, key


def test_without_saved_readings_the_first_poll_is_believed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A new charger, or a first install: zero is a valid reading."""
    updater = _updater(monkeypatch, _Charger(_boot_zero()))
    asyncio.run(updater.async_load_meter_baseline())

    asyncio.run(updater._async_update_data())

    assert updater.snapshot.get("totalEnergy") == 0


def test_a_saved_baseline_does_not_hide_a_confirmed_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    """A replaced board while Home Assistant was down: the zero repeats."""
    monkeypatch.setattr(_FakeStore, "loaded", dict(_SAVED))
    updater = _updater(monkeypatch, _Charger(_boot_zero()))
    asyncio.run(updater.async_load_meter_baseline())

    for _ in range(3):
        asyncio.run(updater._async_update_data())

    assert updater.snapshot.get("totalEnergy") == 0


def test_a_storage_failure_does_not_block_the_updater(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken(_FakeStore):
        async def async_load(self) -> Any:
            raise OSError("disk")

    monkeypatch.setattr(common_network, "Store", Broken)
    updater = _updater(monkeypatch, _Charger(_boot_zero()))
    asyncio.run(updater.async_load_meter_baseline())

    asyncio.run(updater._async_update_data())

    assert updater.snapshot.get("totalEnergy") == 0


def test_the_readings_are_saved_when_they_change_not_on_every_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(common_network.time, "monotonic", lambda: clock[0])
    meters = {"totalEnergy": 10.0, "IEM1": 1.0, "IEM2": 2.0, "IEM1_money": 3.0, "IEM2_money": 4.0}
    charger = _Charger({**_classic_main(), **meters})
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater.async_load_meter_baseline())
    store = _FakeStore.instances[0]

    asyncio.run(updater._async_update_data())
    assert store.saves == [meters]

    # Unchanged readings, and changed ones inside the interval, write nothing.
    asyncio.run(updater._async_update_data())
    charger.main = {**charger.main, "totalEnergy": 10.5}
    clock[0] += METER_SAVE_INTERVAL_SECONDS - 1
    asyncio.run(updater._async_update_data())
    assert len(store.saves) == 1

    clock[0] += 1
    asyncio.run(updater._async_update_data())
    assert store.saves[-1] == {**meters, "totalEnergy": 10.5}
    assert len(store.saves) == 2


def test_the_latest_readings_are_saved_when_the_updater_shuts_down(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger({**_classic_main(), "totalEnergy": 10.0})
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater.async_load_meter_baseline())
    store = _FakeStore.instances[0]
    asyncio.run(updater._async_update_data())
    charger.main = {**charger.main, "totalEnergy": 10.4}
    asyncio.run(updater._async_update_data())
    assert store.saves[-1]["totalEnergy"] == 10.0

    asyncio.run(updater.async_shutdown())

    assert store.saves[-1]["totalEnergy"] == 10.4


def test_a_poll_started_during_unload_schedules_no_delayed_save(monkeypatch: pytest.MonkeyPatch) -> None:
    """Polling must not schedule a save that could land after entry removal."""
    clock = [1000.0]
    monkeypatch.setattr(common_network.time, "monotonic", lambda: clock[0])
    charger = _Charger({**_classic_main(), "totalEnergy": 10.0})
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater.async_load_meter_baseline())
    store = _FakeStore.instances[0]
    asyncio.run(updater._async_update_data())

    updater._shutting_down = True
    charger.main = {**charger.main, "totalEnergy": 10.4}
    clock[0] += METER_SAVE_INTERVAL_SECONDS
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(updater._async_update_data())

    assert [save["totalEnergy"] for save in store.saves] == [10.0]


def test_a_failed_save_does_not_stop_the_unload(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken(_FakeStore):
        async def async_save(self, data: Any) -> None:
            raise OSError("disk")

    monkeypatch.setattr(common_network, "Store", Broken)
    updater = _updater(monkeypatch, _Charger({**_classic_main(), "totalEnergy": 10.0}))
    asyncio.run(updater.async_load_meter_baseline())
    asyncio.run(updater._async_update_data())

    asyncio.run(updater.async_shutdown())

    assert updater._shutting_down


def test_unloading_before_any_reading_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    updater = _updater(monkeypatch, _Charger(_boot_zero()))
    asyncio.run(updater.async_load_meter_baseline())

    asyncio.run(updater.async_shutdown())

    assert _FakeStore.instances[0].saves == []


@pytest.mark.parametrize(
    "saved",
    [None, [], "x", {"totalEnergy": "5"}, {"totalEnergy": True}, {"totalEnergy": -1.0},
     {"totalEnergy": math.nan}, {"totalEnergy": math.inf}, {"unknown": 9.0}],
)
def test_what_storage_hands_back_is_checked(saved: Any) -> None:
    guard = MeterGuard()
    guard.seed(saved)
    assert guard.baseline() == {}
    assert guard.apply({"totalEnergy": 0}) == {"totalEnergy": 0}


def test_a_seed_never_replaces_a_reading_already_accepted() -> None:
    guard = MeterGuard()
    guard.apply({"totalEnergy": 7.0})
    guard.seed({"totalEnergy": 5440.0, "IEM1": 3.0})
    assert guard.baseline() == {"totalEnergy": 7.0, "IEM1": 3.0}


def test_the_readings_live_in_one_store_per_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    updater = _updater(monkeypatch, _Charger(_boot_zero()))
    asyncio.run(updater.async_load_meter_baseline())
    (store,) = _FakeStore.instances
    assert (store.hass, store.version, store.key) == (updater.hass, 1, "eveus_meters_entry-1")


def test_readings_that_match_the_saved_ones_are_not_written_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_FakeStore, "loaded", dict(_SAVED))
    updater = _updater(monkeypatch, _Charger({**_classic_main(), **_SAVED}))
    asyncio.run(updater.async_load_meter_baseline())
    asyncio.run(updater._async_update_data())
    asyncio.run(updater._async_update_data())
    (store,) = _FakeStore.instances
    assert store.saves == []


def test_a_saved_zero_is_a_reading_like_any_other() -> None:
    guard = MeterGuard()
    guard.seed({"IEM1_money": 0, "IEM1": 0.5})
    assert guard.baseline() == {"IEM1_money": 0, "IEM1": 0.5}


# ---------------------------------------------------------------------------
# Audit 2026-11-12 #09: an accepted reset (a lower meter) is written to storage
# at once, before the poll publishes it, so an abrupt restart cannot hold the
# fresh zero against the pre-reset reading and resurrect it. A delayed save is
# lost with the process, so it does not count.
# ---------------------------------------------------------------------------

def _durable(store: _FakeStore) -> dict[str, Any]:
    return store.durable[-1] if store.durable else {}


@pytest.fixture
def _crash_store(monkeypatch: pytest.MonkeyPatch) -> None:
    def delay(self: _FakeStore, data_func: Any, delay: float = 0) -> None:
        self.saves.append(data_func())  # pending: lost on an abrupt restart

    async def save(self: _FakeStore, data: Any) -> None:
        self.saves.append(dict(data))
        self.__dict__.setdefault("durable", []).append(dict(data))

    monkeypatch.setattr(_FakeStore, "async_delay_save", delay)
    monkeypatch.setattr(_FakeStore, "async_save", save)
    monkeypatch.setattr(_FakeStore, "durable", [], raising=False)


@pytest.mark.parametrize(("command", "meters"), [("rstEM1", ("IEM1", "IEM1_money")), ("rstEM2", ("IEM2", "IEM2_money"))])
def test_a_reset_survives_an_abrupt_restart(monkeypatch: pytest.MonkeyPatch, _crash_store: None, command, meters) -> None:
    monkeypatch.setattr(common_network, "Store", _FakeStore)
    charger = _Charger({**_classic_main(), **{key: 100 for key in meters}})
    updater = _updater(monkeypatch, charger)
    updater._schedule_post_command_refresh = lambda: None
    asyncio.run(updater.async_load_meter_baseline())
    asyncio.run(updater._async_update_data())
    store = _FakeStore.instances[-1]
    assert asyncio.run(updater.send_command(command, 0, retry=False))
    charger.main.update({key: 0 for key in meters})
    asyncio.run(updater._async_update_data())
    assert all(updater.snapshot.get(key) == 0 for key in meters)
    assert all(_durable(store).get(key) == 0 for key in meters), "reset not durable before publication"
    # Abrupt process loss: no shutdown flush, only what was written durably.
    monkeypatch.setattr(_FakeStore, "loaded", dict(_durable(store)))
    fresh = _updater(monkeypatch, charger)
    asyncio.run(fresh.async_load_meter_baseline())
    asyncio.run(fresh._async_update_data())
    assert all(fresh.snapshot.get(key) == 0 for key in meters)


def test_a_confirmed_app_reset_is_written_at_once(monkeypatch: pytest.MonkeyPatch, _crash_store: None) -> None:
    from custom_components.eveus.meter_guard import METER_DROP_CONFIRM_POLLS

    monkeypatch.setattr(common_network, "Store", _FakeStore)
    charger = _Charger({**_classic_main(), "IEM1": 100})
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater.async_load_meter_baseline())
    asyncio.run(updater._async_update_data())
    store = _FakeStore.instances[-1]
    charger.main["IEM1"] = 0
    for _ in range(METER_DROP_CONFIRM_POLLS):
        asyncio.run(updater._async_update_data())
    assert updater.snapshot.get("IEM1") == 0
    assert _durable(store).get("IEM1") == 0


@pytest.mark.parametrize("gap", ["timeout", "cancelled", "missing", "invalid", "negative"])
async def test_meter_drop_evidence_does_not_cross_poll_gaps(monkeypatch, gap):
    monkeypatch.setattr(_FakeStore, "loaded", dict(_SAVED))
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: 1000.0, time=lambda: 1000.0,
    ))
    monkeypatch.setattr(common_network, "async_call_later", lambda *_: lambda: None)
    monkeypatch.setattr(common_network, "async_dispatcher_send", lambda *_: None)
    charger = _Charger({**_classic_main(), **_SAVED})
    updater = _updater(monkeypatch, charger)
    await updater.async_load_meter_baseline()
    store = _FakeStore.instances[-1]
    fetch_json = common_network.fetch_json
    timed_out = False
    entered = asyncio.Event()
    blocked = False

    async def fetch(session, url, **kwargs):
        if timed_out:
            raise TimeoutError
        if blocked:
            entered.set()
            await asyncio.Future()
        return await fetch_json(session, url, **kwargs)

    monkeypatch.setattr(common_network, "fetch_json", fetch)
    for _ in range(2):
        charger.main["totalEnergy"] = 0
        await updater._async_update_data()
        if gap == "timeout":
            timed_out = True
            with pytest.raises(UpdateFailed):
                await updater._async_update_data()
            timed_out = False
        elif gap == "cancelled":
            blocked = True
            entered.clear()
            poll = asyncio.create_task(updater._async_update_data())
            await asyncio.wait_for(entered.wait(), 1)
            poll.cancel()
            with pytest.raises(asyncio.CancelledError):
                await poll
            blocked = False
        else:
            del charger.main["totalEnergy"]
            if gap == "invalid":
                charger.main["totalEnergy"] = "bad reading"
            elif gap == "negative":
                charger.main["totalEnergy"] = -1
            await updater._async_update_data()

    charger.main["totalEnergy"] = 0
    await updater._async_update_data()
    assert updater._meter_guard.baseline()["totalEnergy"] == _SAVED["totalEnergy"], (
        "isolated meter dips were accepted as a consecutive drop"
    )
    assert store.saves == []


def test_growth_still_waits_for_the_save_interval(monkeypatch: pytest.MonkeyPatch, _crash_store: None) -> None:
    monkeypatch.setattr(common_network, "Store", _FakeStore)
    charger = _Charger({**_classic_main(), "IEM1": 100})
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater.async_load_meter_baseline())
    asyncio.run(updater._async_update_data())
    store = _FakeStore.instances[-1]
    writes = len(store.saves)
    charger.main["IEM1"] = 101
    asyncio.run(updater._async_update_data())
    assert len(store.saves) == writes
    assert _durable(store) == {}


def test_a_reset_seen_while_shutting_down_is_not_written(monkeypatch) -> None:
    """Mutation round 4.31.0: an unloading entry writes no meter file; the
    reset is saved by the run that sees it next."""
    from custom_components.eveus.common_network import EveusUpdater

    saved: list[dict] = []

    class _Store:
        async def async_save(self, data) -> None:
            saved.append(dict(data))

    updater = EveusUpdater.__new__(EveusUpdater)
    updater._meter_store = _Store()
    updater._meter_saved = {"totalEnergy": 500.0}
    reset = {"totalEnergy": 1.0, "reset_at": {"totalEnergy": "2026-12-24T10:00:00+00:00"}}
    updater._shutting_down = True
    asyncio.run(updater._persist_meter_reset(reset))
    assert saved == []
    updater._shutting_down = False
    asyncio.run(updater._persist_meter_reset(reset))
    assert saved == [reset]


async def test_acknowledged_reset_survives_a_stale_meter_poll(monkeypatch):
    monkeypatch.setattr(_FakeStore, "loaded", {"IEM1": 100, "IEM1_money": 20})
    charger = _Charger({**_classic_main(), "IEM1": 100, "IEM1_money": 20})
    updater = _updater(monkeypatch, charger)
    monkeypatch.setattr(updater, "_schedule_post_command_refresh", lambda: None)
    await updater.async_load_meter_baseline()
    await updater._async_update_data()

    assert await updater.send_command("rstEM1", 0, retry=False)
    await updater._async_update_data()
    assert updater.snapshot.get("IEM1") == 100

    charger.main.update(IEM1=0, IEM1_money=0)
    await updater._async_update_data()
    assert updater.snapshot.get("IEM1") == 0
    assert updater.snapshot.get("IEM1_money") == 0
    assert _FakeStore.instances[-1].saves[-1]["IEM1"] == 0


async def test_cancelled_reset_save_does_not_accept_the_meter_drop(monkeypatch):
    monkeypatch.setattr(_FakeStore, "loaded", {"IEM1": 100})
    charger = _Charger({**_classic_main(), "IEM1": 0})
    updater = _updater(monkeypatch, charger)
    await updater.async_load_meter_baseline()
    for _ in range(2):
        await updater._async_update_data()

    store = _FakeStore.instances[-1]
    entered = asyncio.Event()
    save = store.async_save

    async def wait_to_save(data):
        entered.set()
        await asyncio.Future()

    monkeypatch.setattr(store, "async_save", wait_to_save)
    poll = asyncio.create_task(updater._async_update_data())
    await asyncio.wait_for(entered.wait(), 1)
    poll.cancel()
    with pytest.raises(asyncio.CancelledError):
        await poll

    assert updater.snapshot.get("IEM1") is None
    assert updater._meter_guard.baseline()["IEM1"] == 100
    monkeypatch.setattr(store, "async_save", save)
    for _ in range(2):
        await updater._async_update_data()
        assert updater.snapshot.get("IEM1") is None
    await updater._async_update_data()
    assert updater.snapshot.get("IEM1") == 0


async def test_shutdown_discards_a_late_meter_reset_before_storage(monkeypatch, tmp_path):
    from homeassistant.core import CoreState, HomeAssistant

    hass = HomeAssistant(str(tmp_path))
    hass.set_state(CoreState.running)
    entry = SimpleNamespace(entry_id="entry", async_on_unload=lambda callback: None)
    updater = EveusUpdater(TEST_HOST, TEST_USERNAME, TEST_PASSWORD, hass, config_entry=entry)
    monkeypatch.setattr(updater, "get_session", lambda: None)
    monkeypatch.setattr(_FakeStore, "loaded", {"IEM1": 100})
    await updater.async_load_meter_baseline()

    entered, release = asyncio.Event(), asyncio.Event()
    wait = False

    async def fetch(_session, _url, **_kwargs):
        if wait:
            entered.set()
            await release.wait()
        return {"state": 2, "currentSet": 16, "verFWMain": "R3.05.8", "IEM1": 0}

    monkeypatch.setattr(common_network, "fetch_json", fetch)
    for _ in range(2):
        await updater._async_update_data()
    wait = True
    poll = asyncio.create_task(updater._async_update_data())
    try:
        await asyncio.wait_for(entered.wait(), 1)
        hass.set_state(CoreState.stopping)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await poll

    assert updater.snapshot.get("IEM1") is None
    assert updater._meter_guard.baseline()["IEM1"] == 100
    assert _FakeStore.instances[-1].saves == []


@pytest.mark.parametrize(("elapsed", "expected"), [(61, 0), (121, 100)], ids=["brief-outage", "stale"])
async def test_reset_acknowledgement_allows_a_brief_outage(monkeypatch, elapsed, expected):
    from custom_components.eveus import meter_guard

    now = 1000.0
    monkeypatch.setattr(meter_guard, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(common_network, "time", SimpleNamespace(
        monotonic=lambda: now, time=lambda: now,
    ))
    monkeypatch.setattr(common_network, "async_dispatcher_send", lambda *_: None)
    charger = _Charger({**_classic_main(), "IEM1": 100})
    updater = _updater(monkeypatch, charger)
    monkeypatch.setattr(updater, "_schedule_post_command_refresh", lambda: None)
    await updater._async_update_data()
    assert await updater.send_command("rstEM1", 0, retry=False)

    fetch_json = common_network.fetch_json
    offline = True

    async def fetch(*args, **kwargs):
        if offline:
            raise TimeoutError
        return await fetch_json(*args, **kwargs)

    monkeypatch.setattr(common_network, "fetch_json", fetch)
    for now in (1030.0, 1050.0):
        with pytest.raises(UpdateFailed):
            await updater._async_update_data()
    offline = False
    now = 1000.0 + elapsed
    charger.main["IEM1"] = 0
    await updater._async_update_data()
    assert updater.snapshot.get("IEM1") == expected


async def test_a_reset_saved_while_stopping_is_what_the_shutdown_keeps(monkeypatch):
    """Review A1: the reset reached the disk; the guard must match it, or the
    shutdown save writes the old count back over it."""
    monkeypatch.setattr(_FakeStore, "loaded", {"IEM1": 100})
    charger = _Charger({**_classic_main(), "IEM1": 0})
    updater = _updater(monkeypatch, charger)
    await updater.async_load_meter_baseline()
    for _ in range(2):
        await updater._async_update_data()

    store = _FakeStore.instances[-1]
    entered, release = asyncio.Event(), asyncio.Event()
    save = store.async_save

    async def slow_save(data):
        entered.set()
        await release.wait()
        await save(data)

    monkeypatch.setattr(store, "async_save", slow_save)
    poll = asyncio.create_task(updater._async_update_data())
    await asyncio.wait_for(entered.wait(), 1)
    updater._shutting_down = True  # the entry unloads during the write
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await poll

    assert store.saves[-1]["IEM1"] == 0
    assert updater._meter_guard.baseline()["IEM1"] == 0


async def test_review_r3_a_poll_handed_the_held_data_is_not_a_new_poll(monkeypatch):
    """The SOC limit's Disable-limits hold ends only on a poll that read the
    charger after the write; a call answered with the data already held, or a
    skipped one, read nothing."""
    charger = _Charger({**_classic_main(), "IEM1": 5})
    updater = _updater(monkeypatch, charger)
    updater.data = await updater._async_update_data()
    started = updater.polls_started
    await updater._poll_lock.acquire()  # a poll is still waiting for the charger
    try:
        assert await updater._async_update_data() is updater.data
    finally:
        updater._poll_lock.release()
    assert updater.polls_started == started
    await updater._async_update_data()
    assert updater.polls_started == started + 1


async def test_review_r4_the_shutdown_save_does_not_write_the_old_count_after_a_reset(monkeypatch):
    """The shutdown flush runs while the reset is still being written: what it
    saves last must be the reset, not the guard's old count."""
    monkeypatch.setattr(_FakeStore, "loaded", {"IEM1": 100})
    charger = _Charger({**_classic_main(), "IEM1": 0})
    updater = _updater(monkeypatch, charger)
    await updater.async_load_meter_baseline()
    for _ in range(2):
        await updater._async_update_data()

    store = _FakeStore.instances[-1]
    entered, release = asyncio.Event(), asyncio.Event()
    save = store.async_save
    first = True

    async def slow_first_save(data):
        # Home Assistant's Store writes in call order: the reset is on disk
        # before a later call's data, however long the call takes to return.
        nonlocal first
        await save(data)
        if first:
            first = False
            entered.set()
            await release.wait()

    monkeypatch.setattr(store, "async_save", slow_first_save)
    poll = asyncio.create_task(updater._async_update_data())
    await asyncio.wait_for(entered.wait(), 1)
    updater._shutting_down = True
    flush = asyncio.create_task(updater._flush_meter_baseline())
    await asyncio.sleep(0)
    release.set()
    await flush
    with pytest.raises(asyncio.CancelledError):
        await poll
    assert store.saves[-1]["IEM1"] == 0
