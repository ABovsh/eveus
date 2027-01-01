"""Seeding Initial SOC from an optional external car SOC sensor."""
import asyncio
import logging
from types import SimpleNamespace

import pytest

from conftest import EveusTestUpdater, HelperHass, disable_state_writes
from custom_components.eveus import number as number_module
from custom_components.eveus import session_start
from custom_components.eveus.const import CONF_EXTERNAL_SOC_ENTITY
from custom_components.eveus.ev_sensors import CachedSOCCalculator
from custom_components.eveus.number import EveusInitialSocNumber

CAR_SOC = "sensor.car_battery_level"


@pytest.fixture(autouse=True)
def _no_dispatcher(monkeypatch):
    """SOC pushes go through the dispatcher, which these unit tests don't run."""
    monkeypatch.setattr(number_module, "async_dispatcher_send", lambda *a, **k: None)


def _build(
    *,
    external: str | None = CAR_SOC,
    car_soc: object = 55,
    capacity: float = 60,
    correction: float = 5,
    seed: float = 20,
):
    """Build an Initial SOC entity wired to a fake charger and car sensor."""
    updater = EveusTestUpdater({})
    updater.config_entry = SimpleNamespace(
        entry_id="entry-id",
        data={CONF_EXTERNAL_SOC_ENTITY: external} if external else {},
    )
    calc = CachedSOCCalculator()
    calc.set_value("battery_capacity", capacity)
    calc.set_value("soc_correction", correction)
    entity = EveusInitialSocNumber(updater, calc, seed=seed, device_number=1)
    entity.hass = HelperHass({CAR_SOC: car_soc} if car_soc is not None else {})
    disable_state_writes(entity)
    return entity, updater, calc


def _poll(entity, updater, state, *, session_energy=0.0, success=True, session_time=None):
    """Feed one coordinator poll with the given device state.

    ``session_energy=None`` omits the field entirely, which the charger does
    only in an incomplete reply; every normal poll carries it. The session
    clock (``sessionTime``) is sent only when given.
    """
    payload: dict[str, object] = {"state": state}
    if session_energy is not None:
        payload["sessionEnergy"] = session_energy
    if session_time is not None:
        payload["sessionTime"] = session_time
    updater.data = payload
    updater.last_update_success = success
    entity._handle_coordinator_update()


def test_session_start_seeds_initial_soc_from_car_sensor() -> None:
    """Connected -> Charging copies the car's SOC into Initial SOC."""
    entity, updater, calc = _build(car_soc=55)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 55
    assert calc.initial_soc == 55


def test_without_a_configured_sensor_initial_soc_is_untouched() -> None:
    """No external sensor configured: manual entry keeps working unchanged."""
    entity, updater, _ = _build(external=None, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 20


def test_energy_already_delivered_is_backed_out_of_the_anchor() -> None:
    """A late-observed session start must not double-count delivered energy."""
    entity, updater, _ = _build(car_soc=60, capacity=60, correction=5)

    _poll(entity, updater, 4, session_energy=5.0)

    # 60% minus 5 kWh grid * 0.95 efficiency on a 60 kWh pack.
    assert entity.native_value == pytest.approx(60 - 5.0 * 0.95 / 60 * 100)


def test_seeding_happens_once_per_plug_in_cycle() -> None:
    """A pause/resume inside the same session must not re-anchor."""
    entity, updater, _ = _build(car_soc=55)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    entity.hass = HelperHass({CAR_SOC: 70})
    _poll(entity, updater, 6)
    _poll(entity, updater, 4)

    assert entity.native_value == 55


def test_manual_override_survives_the_rest_of_the_session() -> None:
    """A value the user sets after the seed is never overwritten mid-session."""
    entity, updater, _ = _build(car_soc=55)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    asyncio.run(entity.async_set_native_value(42))
    _poll(entity, updater, 6)
    _poll(entity, updater, 4)

    assert entity.native_value == 42


@pytest.mark.parametrize("reload", [False, True])
def test_manual_soc_wins_when_the_car_sensor_recovers_later(monkeypatch, reload) -> None:
    """A sleeping car must not replace a correction with its later reading."""
    entity, updater, _ = _build(car_soc="unavailable")
    _poll(entity, updater, 4)
    asyncio.run(entity.async_set_native_value(42))
    if reload:
        stored = entity.extra_restore_state_data.as_dict()
        _reload(entity, monkeypatch, restored_value=42, seeded=stored["seeded"])
    entity.hass = HelperHass({CAR_SOC: 85})
    _poll(entity, updater, 4)
    assert entity.native_value == 42
    _poll(entity, updater, 2)
    _poll(entity, updater, 4)
    assert entity.native_value == 85


def test_next_plug_in_cycle_seeds_again() -> None:
    """Unplugging ends the session, so the next one reads the car again."""
    entity, updater, _ = _build(car_soc=55)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    _poll(entity, updater, 2)
    entity.hass = HelperHass({CAR_SOC: 70})
    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 70


def test_error_state_does_not_end_the_session() -> None:
    """Error hides the plug status, so it must not re-arm the seeding."""
    entity, updater, _ = _build(car_soc=55)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    entity.hass = HelperHass({CAR_SOC: 70})
    _poll(entity, updater, 7)
    _poll(entity, updater, 4)

    assert entity.native_value == 55


@pytest.mark.parametrize("bad", ["unknown", "unavailable", "abc", "120", "-5", ""])
def test_unusable_car_reading_leaves_the_value_alone(bad) -> None:
    """Anything that isn't a plausible percentage is ignored."""
    entity, updater, _ = _build(car_soc=bad, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 20


def test_missing_car_entity_leaves_the_value_alone() -> None:
    """A renamed or removed sensor must not blank Initial SOC."""
    entity, updater, _ = _build(car_soc=None, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 20


def test_a_sleeping_car_is_chased_until_it_wakes() -> None:
    """A car asleep at the start is picked up later in the same session."""
    entity, updater, _ = _build(car_soc="unavailable", seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    entity.hass = HelperHass({CAR_SOC: 62})
    _poll(entity, updater, 6, session_energy=2.0)

    assert entity.native_value == pytest.approx(62 - 2.0 * 0.95 / 60 * 100)


def test_a_restarted_session_seeds_after_a_failed_first_read() -> None:
    """Charge Complete back to Charging is a new attempt, rebased on the meter."""
    entity, updater, _ = _build(car_soc="unavailable", seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    entity.hass = HelperHass({CAR_SOC: 62})
    _poll(entity, updater, 5, session_energy=2.0)
    _poll(entity, updater, 4, session_energy=2.0)

    assert entity.native_value == pytest.approx(62 - 2.0 * 0.95 / 60 * 100)


def test_a_failed_poll_itself_never_seeds() -> None:
    """Stale meter data must not be rebased against a live car reading."""
    entity, updater, _ = _build(car_soc=55, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4, session_energy=8.0, success=False)

    assert entity.native_value == 20


def test_corrupt_session_energy_blocks_seeding() -> None:
    """Without a trustworthy delivered figure the anchor cannot be computed."""
    entity, updater, _ = _build(car_soc=55, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4, session_energy="not-a-number")

    assert entity.native_value == 20


def test_a_manually_set_value_is_still_clamped_into_the_entity_range() -> None:
    """The slider itself keeps clamping; only the automatic anchor refuses."""
    entity, _, _ = _build(car_soc=None, seed=20)

    asyncio.run(entity.async_set_native_value(140))

    assert entity.native_value == 100


# ---------------------------------------------------------------------------
# Options flow: picking, keeping and clearing the sensor
# ---------------------------------------------------------------------------

def _options_flow(entry_data: dict):
    """Build an options flow over a fake entry that records what it stores."""
    from custom_components.eveus import config_flow

    entry = SimpleNamespace(data=dict(entry_data), unique_id="host", entry_id="opt-entry")

    class _ConfigEntries:
        def async_update_entry(self, target, *, data):
            target.data = data

        async def async_reload(self, entry_id):
            return True

    flow = config_flow.EveusOptionsFlow(entry)
    flow.hass = SimpleNamespace(
        config_entries=_ConfigEntries(),
        states=SimpleNamespace(get=lambda entity_id: None),
    )
    flow.async_show_form = lambda *, step_id, data_schema=None, **kw: {
        "type": "form",
        "step_id": step_id,
        "data_schema": data_schema,
    }
    flow.async_create_entry = lambda *, title, data: {"type": "create_entry"}
    return flow, entry


def test_options_flow_stores_the_chosen_car_sensor() -> None:
    from custom_components.eveus.const import CONF_SOC_MODE, SOC_MODE_ADVANCED

    flow, entry = _options_flow(
        {CONF_SOC_MODE: SOC_MODE_ADVANCED, "battery_capacity": 60, "soc_correction": 5}
    )

    asyncio.run(
        flow.async_step_init(
            {CONF_SOC_MODE: SOC_MODE_ADVANCED, CONF_EXTERNAL_SOC_ENTITY: CAR_SOC}
        )
    )

    assert entry.data[CONF_EXTERNAL_SOC_ENTITY] == CAR_SOC


def test_options_flow_clears_the_sensor_when_the_field_is_emptied() -> None:
    from custom_components.eveus.const import CONF_SOC_MODE, SOC_MODE_ADVANCED

    flow, entry = _options_flow(
        {
            CONF_SOC_MODE: SOC_MODE_ADVANCED,
            CONF_EXTERNAL_SOC_ENTITY: CAR_SOC,
            "battery_capacity": 60,
            "soc_correction": 5,
        }
    )

    asyncio.run(flow.async_step_init({CONF_SOC_MODE: SOC_MODE_ADVANCED}))

    assert CONF_EXTERNAL_SOC_ENTITY not in entry.data


def test_the_sensor_can_be_picked_on_the_first_switch_to_advanced() -> None:
    """Basic hides the picker, so the SOC step is where the switcher picks one."""
    from custom_components.eveus.const import (
        CONF_BATTERY_CAPACITY,
        CONF_SOC_CORRECTION,
        CONF_SOC_MODE,
        SOC_MODE_ADVANCED,
        SOC_MODE_BASIC,
    )

    flow, entry = _options_flow({CONF_SOC_MODE: SOC_MODE_BASIC})

    form = asyncio.run(flow.async_step_init({CONF_SOC_MODE: SOC_MODE_ADVANCED}))
    assert form["step_id"] == "soc"
    asyncio.run(
        flow.async_step_soc(
            {
                CONF_BATTERY_CAPACITY: 60,
                CONF_SOC_CORRECTION: 5,
                CONF_EXTERNAL_SOC_ENTITY: CAR_SOC,
            }
        )
    )

    assert entry.data[CONF_EXTERNAL_SOC_ENTITY] == CAR_SOC


def test_basic_mode_does_not_offer_the_picker() -> None:
    """There is no Initial SOC in Basic mode, so the field has nothing to fill."""
    from custom_components.eveus.const import CONF_SOC_MODE, SOC_MODE_BASIC

    flow, _entry = _options_flow({CONF_SOC_MODE: SOC_MODE_BASIC})

    form = asyncio.run(flow.async_step_init())

    assert CONF_EXTERNAL_SOC_ENTITY not in form["data_schema"].schema


def test_switching_to_basic_keeps_a_stored_sensor() -> None:
    """A form that never showed the field must not be read as clearing it."""
    from custom_components.eveus.const import (
        CONF_SOC_MODE,
        SOC_MODE_ADVANCED,
        SOC_MODE_BASIC,
    )

    flow, entry = _options_flow(
        {
            CONF_SOC_MODE: SOC_MODE_ADVANCED,
            CONF_EXTERNAL_SOC_ENTITY: CAR_SOC,
            "battery_capacity": 60,
            "soc_correction": 5,
        }
    )
    asyncio.run(flow.async_step_init({CONF_SOC_MODE: SOC_MODE_BASIC}))
    assert entry.data[CONF_EXTERNAL_SOC_ENTITY] == CAR_SOC

    flow, entry = _options_flow(entry.data)
    asyncio.run(flow.async_step_init({CONF_SOC_MODE: SOC_MODE_ADVANCED}))

    assert entry.data[CONF_EXTERNAL_SOC_ENTITY] == CAR_SOC


def test_a_payload_without_a_device_state_is_ignored() -> None:
    """A reply missing `state` is not a session start and not a transition."""
    entity, updater, _ = _build(car_soc=55, seed=20)

    _poll(entity, updater, 3)
    updater.data = {}
    entity._handle_coordinator_update()

    assert entity.native_value == 20


def test_missing_battery_capacity_blocks_a_rebased_seed() -> None:
    """Delivered energy can't be converted to percent without a capacity."""
    entity, updater, calc = _build(car_soc=55, seed=20)
    calc.set_value("battery_capacity", None)

    _poll(entity, updater, 4, session_energy=3.0)

    assert entity.native_value == 20


def test_seeding_is_skipped_before_the_entity_is_added_to_hass() -> None:
    """No hass yet means no state machine to read the car sensor from."""
    entity, updater, _ = _build(car_soc=55, seed=20)
    entity.hass = None

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 20


def test_reconfigure_keeps_the_chosen_car_sensor() -> None:
    """Changing host or credentials must not silently drop the sensor choice."""
    from custom_components.eveus.config_flow import _merge_entry_data

    existing = {
        "host": "10.0.0.50",
        "username": "eveus",
        CONF_EXTERNAL_SOC_ENTITY: CAR_SOC,
    }
    incoming = {"host": "10.0.0.77", "username": "eveus", "password": "pw"}

    merged = _merge_entry_data(existing, incoming)

    assert merged[CONF_EXTERNAL_SOC_ENTITY] == CAR_SOC


# ---------------------------------------------------------------------------
# Setup flow: picking the sensor during initial setup
# ---------------------------------------------------------------------------

def test_the_setup_flow_offers_the_picker_on_the_soc_step() -> None:
    """Advanced setup collects the sensor alongside capacity and correction."""
    from custom_components.eveus.config_flow import build_soc_step_schema

    schema = build_soc_step_schema(
        SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: None))
    )

    assert CONF_EXTERNAL_SOC_ENTITY in schema.schema


def test_the_setup_flow_stores_the_sensor_picked_during_setup() -> None:
    """The pick lands in entry data, ready for the Initial SOC entity."""
    from custom_components.eveus import config_flow
    from custom_components.eveus.const import (
        CONF_BATTERY_CAPACITY,
        CONF_SOC_CORRECTION,
        CONF_SOC_MODE,
        SOC_MODE_ADVANCED,
    )

    flow = config_flow.ConfigFlow()
    flow.hass = SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: None))
    flow._pending_entry = {"title": "Eveus", "data": {CONF_SOC_MODE: SOC_MODE_ADVANCED}}
    flow.async_create_entry = lambda *, title, data: {"data": data}

    entry = asyncio.run(
        flow.async_step_soc(
            {
                CONF_BATTERY_CAPACITY: 60,
                CONF_SOC_CORRECTION: 5,
                CONF_EXTERNAL_SOC_ENTITY: CAR_SOC,
            }
        )
    )

    assert entry["data"][CONF_EXTERNAL_SOC_ENTITY] == CAR_SOC


def test_the_setup_flow_stores_nothing_when_the_picker_is_left_empty() -> None:
    """The field is optional; skipping it must not write an empty key."""
    from custom_components.eveus import config_flow
    from custom_components.eveus.const import (
        CONF_BATTERY_CAPACITY,
        CONF_SOC_CORRECTION,
        CONF_SOC_MODE,
        SOC_MODE_ADVANCED,
    )

    flow = config_flow.ConfigFlow()
    flow.hass = SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: None))
    flow._pending_entry = {"title": "Eveus", "data": {CONF_SOC_MODE: SOC_MODE_ADVANCED}}
    flow.async_create_entry = lambda *, title, data: {"data": data}

    entry = asyncio.run(
        flow.async_step_soc({CONF_BATTERY_CAPACITY: 60, CONF_SOC_CORRECTION: 5})
    )

    assert CONF_EXTERNAL_SOC_ENTITY not in entry["data"]


# ---------------------------------------------------------------------------
# Invariant: a session is a PLUG-IN, not a charge
# ---------------------------------------------------------------------------

def test_ten_pauses_without_unplugging_stay_one_session() -> None:
    """The charger's energy counter is plug-based, so the anchor must be too.

    Pausing, stopping and completing all leave the car plugged in and leave
    ``sessionEnergy`` accumulating. Re-anchoring on any of them would subtract
    energy that is still on the meter and make every SOC figure wrong for the
    rest of the plug-in cycle.
    """
    entity, updater, calc = _build(car_soc=40, capacity=60, correction=0, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    assert entity.native_value == 40

    delivered = 0.0
    for cycle, interruption in enumerate([6, 3, 5, 6, 7, 3, 6, 5, 7, 6]):
        delivered += 1.2
        _poll(entity, updater, 4, session_energy=delivered)
        # The car reports its real, rising SOC throughout; it must be ignored.
        entity.hass = HelperHass({CAR_SOC: 40 + (cycle + 1) * 2})
        _poll(entity, updater, interruption, session_energy=delivered)

    _poll(entity, updater, 4, session_energy=delivered)

    assert entity.native_value == 40
    # 12 kWh into a 60 kWh pack at 0% loss = +20 points, accumulated across all
    # ten interruptions rather than restarting at any of them.
    assert delivered == pytest.approx(12.0)
    assert calc.get_soc_percent(delivered) == 60


def test_unplugging_is_the_only_thing_that_starts_a_new_session() -> None:
    """Standby (2) is the unplugged state, and only it re-arms the seeding."""
    entity, updater, _ = _build(car_soc=40, capacity=60, correction=0, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4, session_energy=6.0)
    entity.hass = HelperHass({CAR_SOC: 50})
    _poll(entity, updater, 2)
    _poll(entity, updater, 3)
    _poll(entity, updater, 4, session_energy=0.0)

    assert entity.native_value == 50


# ---------------------------------------------------------------------------
# Retrying the seed for the rest of the plug-in cycle
# ---------------------------------------------------------------------------

def test_a_car_that_wakes_mid_session_is_picked_up() -> None:
    """The seed is retried every poll until it lands, then rebased."""
    entity, updater, _ = _build(car_soc="unavailable", seed=20, capacity=60, correction=5)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    _poll(entity, updater, 4, session_energy=3.0)
    entity.hass = HelperHass({CAR_SOC: 45})
    _poll(entity, updater, 4, session_energy=6.0)

    assert entity.native_value == pytest.approx(45 - 6.0 * 0.95 / 60 * 100)


def test_a_pause_rescues_a_missed_seed_exactly_like_a_stop() -> None:
    """Which resume state the charger reports must not change the outcome."""
    entity, updater, _ = _build(car_soc="unavailable", seed=20, capacity=60, correction=5)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    entity.hass = HelperHass({CAR_SOC: 62})
    _poll(entity, updater, 6, session_energy=2.0)
    _poll(entity, updater, 4, session_energy=2.0)

    assert entity.native_value == pytest.approx(62 - 2.0 * 0.95 / 60 * 100)


def test_a_transition_across_a_failed_poll_still_seeds() -> None:
    """A Wi-Fi blip at the session start must not cost the whole cycle."""
    entity, updater, _ = _build(car_soc=55, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4, success=False)
    _poll(entity, updater, 4)

    assert entity.native_value == 55


def test_an_incomplete_reply_at_the_seed_point_is_retried() -> None:
    """A missing sessionEnergy blocks one attempt, not the whole session."""
    entity, updater, _ = _build(car_soc=44, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4, session_energy=None)
    _poll(entity, updater, 4)

    assert entity.native_value == 44


def test_an_anchor_below_zero_is_rejected_not_clamped() -> None:
    """A nonsense rebase must leave the user's value alone, not read 0%."""
    entity, updater, _ = _build(car_soc=55, seed=20, capacity=60, correction=0)
    _poll(entity, updater, 3)
    entity.hass = HelperHass({CAR_SOC: 1})

    _poll(entity, updater, 4, session_energy=10.0)

    assert entity.native_value == 20


def test_a_reading_below_what_was_delivered_is_the_level_at_a_missed_start() -> None:
    """Nobody saw the charge begin and the car sleeps: it last spoke before it."""
    entity, updater, calc = _build(car_soc=30, seed=55, capacity=12, correction=0)

    _poll(entity, updater, 4, session_energy=4.0)

    assert entity.native_value == 30
    assert calc.last_seed["seeded"] is True


# ---------------------------------------------------------------------------
# Logging: why a seed did or did not happen
# ---------------------------------------------------------------------------

def test_a_successful_seed_is_logged_once(caplog) -> None:
    """The automatic write is visible in the log with its value."""
    entity, updater, _ = _build(car_soc=55, seed=20)

    with caplog.at_level(logging.INFO, logger=number_module._LOGGER.name):
        _poll(entity, updater, 3)
        _poll(entity, updater, 4)
        _poll(entity, updater, 4, session_energy=2.0)

    seeded = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(seeded) == 1
    assert CAR_SOC in seeded[0].getMessage()
    assert "55" in seeded[0].getMessage()


@pytest.mark.parametrize(
    ("car_soc", "session_energy", "fragment"),
    [
        ("unavailable", 0.0, "unavailable"),
        (150, 0.0, "outside"),
        (55, None, "session energy"),
        (55, "not-a-number", "session energy"),
    ],
)
def test_a_failed_seed_logs_why(caplog, car_soc, session_energy, fragment) -> None:
    """Each distinct reason a seed cannot happen names itself in the log."""
    entity, updater, _ = _build(car_soc=car_soc, seed=20)

    with caplog.at_level(logging.WARNING, logger=number_module._LOGGER.name):
        _poll(entity, updater, 3)
        _poll(entity, updater, 4, session_energy=session_energy)

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert fragment in warnings[0].getMessage().lower()


def test_a_missing_capacity_names_itself_in_the_log(caplog) -> None:
    """A rebase blocked by unusable SOC helpers is distinguishable."""
    entity, updater, calc = _build(car_soc=55, seed=20)
    calc.set_value("battery_capacity", None)

    with caplog.at_level(logging.WARNING, logger=number_module._LOGGER.name):
        _poll(entity, updater, 4, session_energy=3.0)

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "capacity" in warnings[0].getMessage().lower()


def test_the_warning_is_not_repeated_on_every_poll(caplog) -> None:
    """A retry every 30s must not fill the log with the same complaint."""
    entity, updater, _ = _build(car_soc="unavailable", seed=20)

    with caplog.at_level(logging.WARNING, logger=number_module._LOGGER.name):
        _poll(entity, updater, 3)
        for _ in range(10):
            _poll(entity, updater, 4)

    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_a_new_plug_in_cycle_warns_again(caplog) -> None:
    """Unplugging re-arms the warning as well as the seed."""
    entity, updater, _ = _build(car_soc="unavailable", seed=20)

    with caplog.at_level(logging.WARNING, logger=number_module._LOGGER.name):
        _poll(entity, updater, 3)
        _poll(entity, updater, 4)
        _poll(entity, updater, 2)
        _poll(entity, updater, 3)
        _poll(entity, updater, 4)

    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2


def test_a_late_success_after_warnings_is_still_logged(caplog) -> None:
    """The car waking up mid-session is recorded, not swallowed by the warning."""
    entity, updater, _ = _build(car_soc="unavailable", seed=20)

    with caplog.at_level(logging.INFO, logger=number_module._LOGGER.name):
        _poll(entity, updater, 3)
        _poll(entity, updater, 4)
        entity.hass = HelperHass({CAR_SOC: 45})
        _poll(entity, updater, 4, session_energy=2.0)

    assert len([r for r in caplog.records if r.levelno == logging.INFO]) == 1


# ---------------------------------------------------------------------------
# No effect, and no log noise, for anyone not using the feature
# ---------------------------------------------------------------------------

def test_no_sensor_configured_logs_nothing_at_all(caplog) -> None:
    """The overwhelming majority of users must not see a single new line."""
    entity, updater, _ = _build(external=None, seed=20)

    with caplog.at_level(logging.DEBUG, logger=number_module._LOGGER.name):
        _poll(entity, updater, 3)
        for energy in (0.0, 2.0, 5.0, 9.0):
            _poll(entity, updater, 4, session_energy=energy)
        _poll(entity, updater, 2)

    assert caplog.records == []


def test_a_configured_sensor_logs_once_per_cycle_not_once_per_poll(caplog) -> None:
    """A 30s poll across a long night must leave two lines, not a hundred."""
    entity, updater, _ = _build(car_soc=55, seed=20)

    with caplog.at_level(logging.DEBUG, logger=number_module._LOGGER.name):
        _poll(entity, updater, 3)
        for energy in range(40):
            _poll(entity, updater, 4, session_energy=float(energy))
        _poll(entity, updater, 2)
        entity.hass = HelperHass({CAR_SOC: "unavailable"})
        _poll(entity, updater, 3)
        for energy in range(40):
            _poll(entity, updater, 4, session_energy=float(energy))

    assert len(caplog.records) == 2


@pytest.mark.parametrize("mode", ["basic", "advanced"])
def test_only_advanced_mode_builds_the_initial_soc_entity(mode) -> None:
    """Basic mode has no Initial SOC entity, so nothing can seed or log there."""
    from custom_components.eveus.ev_sensors import CachedSOCCalculator
    from custom_components.eveus.number import async_setup_entry

    added: list = []
    updater = EveusTestUpdater({"currentSet": "10"})
    entry = SimpleNamespace(
        data={
            "soc_mode": mode,
            "model": "16A",
            CONF_EXTERNAL_SOC_ENTITY: CAR_SOC,
        },
        runtime_data=SimpleNamespace(
            updater=updater,
            device_number=1,
            soc_calculator=CachedSOCCalculator(),
        ),
    )

    asyncio.run(async_setup_entry(None, entry, added.extend))

    built = any(isinstance(e, EveusInitialSocNumber) for e in added)
    assert built is (mode == "advanced")


# ---------------------------------------------------------------------------
# Surviving a config-entry reload mid-session
# ---------------------------------------------------------------------------

def _reload(entity, monkeypatch, *, restored_value, seeded, session_time=None, session_energy=None, session_time_at=None):
    """Bring the entity up the way HA does after a reload, with stored data."""
    monkeypatch.setattr(
        number_module.BaseEveusEntity,
        "async_added_to_hass",
        lambda self: asyncio.sleep(0),
    )

    async def fake_number_data(self):
        return SimpleNamespace(native_value=restored_value)

    async def fake_extra_data(self):
        stored = {"seeded": seeded}
        if session_time is not None:
            stored["session_time"] = session_time
        if session_energy is not None:
            stored["session_energy"] = session_energy
        if session_time_at is not None:
            stored["session_time_at"] = session_time_at
        return SimpleNamespace(as_dict=lambda: stored)

    monkeypatch.setattr(
        type(entity), "async_get_last_number_data", fake_number_data, raising=False
    )
    monkeypatch.setattr(
        type(entity), "async_get_last_extra_data", fake_extra_data, raising=False
    )
    asyncio.run(entity.async_added_to_hass())


def test_a_reload_mid_session_keeps_a_hand_corrected_value(monkeypatch) -> None:
    """Saving options mid-charge must not revert a correction the user made."""
    entity, updater, _ = _build(car_soc=55, seed=42)

    _reload(entity, monkeypatch, restored_value=42, seeded=True)
    _poll(entity, updater, 4, session_energy=10.0)

    assert entity.native_value == 42


def test_a_reload_before_any_seed_still_retries(monkeypatch) -> None:
    """An unseeded cycle must keep trying across a reload, rebased as usual."""
    entity, updater, _ = _build(car_soc=55, seed=20, capacity=60, correction=5)

    _reload(entity, monkeypatch, restored_value=20, seeded=False)
    _poll(entity, updater, 4, session_energy=10.0)

    assert entity.native_value == pytest.approx(55 - 10.0 * 0.95 / 60 * 100)


def test_unplugging_after_a_reload_re_arms_seeding(monkeypatch) -> None:
    """A restored seeded flag must not block the next plug-in cycle."""
    entity, updater, _ = _build(car_soc=55, seed=42)

    _reload(entity, monkeypatch, restored_value=42, seeded=True)
    _poll(entity, updater, 4, session_energy=10.0)
    _poll(entity, updater, 2)
    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 55


def test_unplug_seen_during_setup_cannot_restore_the_previous_cycles_soc_latch(monkeypatch) -> None:
    """An unplug before entity addition is just as real as a later poll."""
    from unittest.mock import AsyncMock
    from test_soc_limit import _make

    entity, updater, calc = _build(car_soc=25, seed=85)
    updater.data = {"state": 2, "sessionEnergy": 0.0}
    # The coordinator's first poll happens before platforms restore their entities.
    _reload(entity, monkeypatch, restored_value=85, seeded=True)
    _poll(entity, updater, 4, session_energy=0.0)
    updater.data.update(evseEnabled=0, suspendLimits=0)
    updater.send_command = AsyncMock(return_value=True)
    calc.set_value("target_soc", 80)
    controller, _, _ = _make(calc, updater)
    controller.set_enabled(True)
    controller.process()
    updater.send_command.assert_not_awaited()
    assert entity.native_value == 25


@pytest.mark.parametrize(("state", "success"), [(3, True), (4, True), (5, True), (6, True), (7, True), (255, True), (2, False)])
def test_restored_soc_latch_survives_when_setup_does_not_prove_an_unplug(
    monkeypatch, state, success,
) -> None:
    entity, updater, _ = _build(car_soc=25, seed=42)
    updater.data = {"state": state, "sessionEnergy": 10.0}
    updater.last_update_success = success
    _reload(entity, monkeypatch, restored_value=42, seeded=True)
    _poll(entity, updater, 4, session_energy=10.0)
    assert entity.native_value == 42


def test_the_seeded_flag_is_written_into_the_stored_state() -> None:
    """The flag only survives a reload if it is actually persisted."""
    entity, updater, _ = _build(car_soc=55, seed=20)

    assert entity.extra_restore_state_data.as_dict()["seeded"] is False
    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    stored = entity.extra_restore_state_data.as_dict()
    assert stored["seeded"] is True
    assert stored["native_value"] == 55


# ---------------------------------------------------------------------------
# The seed outcome reaches the calculator that diagnostics reads
# ---------------------------------------------------------------------------

def test_a_real_seed_records_its_outcome_for_diagnostics() -> None:
    """diagnostics reads last_seed; the seed path must actually populate it."""
    entity, updater, calc = _build(car_soc=55, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert calc.last_seed["seeded"] is True
    assert "55.0%" in calc.last_seed["detail"]
    assert CAR_SOC in calc.last_seed["detail"]


def test_a_real_failure_records_its_reason_for_diagnostics() -> None:
    """The reason in the log must be the reason diagnostics shows."""
    entity, updater, calc = _build(car_soc="unavailable", seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert calc.last_seed["seeded"] is False
    assert "unavailable" in calc.last_seed["detail"]


def test_unplugging_clears_the_recorded_outcome() -> None:
    """A finished cycle's result must not be reported as the current one."""
    entity, updater, calc = _build(car_soc=55, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)
    _poll(entity, updater, 2)

    assert calc.last_seed == {}


def test_a_fresh_install_has_no_stored_seed_flag(monkeypatch) -> None:
    """First ever start: nothing stored, so the cycle is free to seed."""
    entity, updater, _ = _build(car_soc=55, seed=20)
    monkeypatch.setattr(
        number_module.BaseEveusEntity,
        "async_added_to_hass",
        lambda self: asyncio.sleep(0),
    )
    monkeypatch.setattr(
        type(entity), "async_get_last_number_data",
        lambda self: asyncio.sleep(0), raising=False,
    )

    async def no_extra_data(self):
        return None

    monkeypatch.setattr(
        type(entity), "async_get_last_extra_data", no_extra_data, raising=False
    )
    asyncio.run(entity.async_added_to_hass())
    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 55


def test_an_out_of_range_correction_names_itself(caplog) -> None:
    """A corrupt SOC-correction helper blocks the rebase with its own reason."""
    entity, updater, calc = _build(car_soc=55, seed=20)
    calc.set_value("soc_correction", 150)

    with caplog.at_level(logging.WARNING, logger=number_module._LOGGER.name):
        _poll(entity, updater, 4, session_energy=3.0)

    assert entity.native_value == 20
    assert calc.last_seed["seeded"] is False
    assert "correction" in calc.last_seed["detail"].lower()
    assert "150" in calc.last_seed["detail"]


# ---------------------------------------------------------------------------
# Boundaries. Every range check in the seeding path is inclusive on both ends;
# these pin which end, so an off-by-one cannot pass unnoticed.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("car_soc", [0, 100])
def test_the_extreme_car_readings_are_accepted(car_soc) -> None:
    """0% and 100% are real readings, not sentinel values to reject."""
    entity, updater, _ = _build(car_soc=car_soc, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == car_soc


@pytest.mark.parametrize("car_soc", [-1, 101])
def test_a_reading_just_outside_the_range_is_refused(car_soc) -> None:
    """One step past either end is a broken sensor, not a battery level."""
    entity, updater, _ = _build(car_soc=car_soc, seed=20)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4)

    assert entity.native_value == 20


def test_an_anchor_landing_exactly_on_zero_is_accepted() -> None:
    """A car at 0% with nothing delivered anchors at 0, it is not 'out of range'."""
    entity, updater, _ = _build(car_soc=10, seed=20, capacity=60, correction=0)

    # 10% of 60 kWh = 6 kWh; backing exactly that out lands on 0.
    _poll(entity, updater, 4, session_energy=6.0)

    assert entity.native_value == 0


def test_an_anchor_landing_exactly_on_one_hundred_is_accepted() -> None:
    """Nothing delivered yet and a full car anchors at 100."""
    entity, updater, _ = _build(car_soc=100, seed=20, capacity=60, correction=0)

    _poll(entity, updater, 3)
    _poll(entity, updater, 4, session_energy=0.0)

    assert entity.native_value == 100


@pytest.mark.parametrize("correction", [0, 99.9])
def test_the_extreme_usable_corrections_still_rebase(correction) -> None:
    """0% loss and just-under-100% loss are both usable in the rebase."""
    entity, updater, _ = _build(car_soc=80, seed=20, capacity=60, correction=correction)

    _poll(entity, updater, 4, session_energy=2.0)

    expected = 80 - 2.0 * (1 - correction / 100) / 60 * 100
    assert entity.native_value == pytest.approx(expected)


def test_a_hundred_percent_correction_blocks_the_rebase(caplog) -> None:
    """A 100% loss means no energy reaches the battery — the rebase is undefined."""
    entity, updater, calc = _build(car_soc=80, seed=20, capacity=60, correction=100)

    _poll(entity, updater, 4, session_energy=2.0)

    assert entity.native_value == 20
    assert "correction" in calc.last_seed["detail"].lower()


def test_session_energy_exactly_at_the_ceiling_is_still_usable() -> None:
    """MAX_ENERGY_KWH is the largest believable reading, not the first bad one."""
    from custom_components.eveus.const import MAX_ENERGY_KWH

    entity, updater, _ = _build(car_soc=100, seed=20, capacity=MAX_ENERGY_KWH, correction=0)

    _poll(entity, updater, 4, session_energy=float(MAX_ENERGY_KWH))

    assert entity.native_value == 0


def test_the_picker_only_offers_battery_percentage_sensors() -> None:
    """The device-class filter is what keeps the dropdown usable: without it the
    picker lists every sensor in the system and the user cannot find the car."""
    from custom_components.eveus.config_flow import build_soc_step_schema

    schema = build_soc_step_schema(
        SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: None))
    )
    selector = next(
        v for k, v in schema.schema.items()
        if getattr(k, "schema", k) == CONF_EXTERNAL_SOC_ENTITY
    )

    config = selector.config
    assert config["domain"] == ["sensor"]
    assert config["device_class"] == ["battery"]


def test_the_picker_is_prefilled_with_the_stored_sensor() -> None:
    """Reopening the form must show the current pick, not an empty field, or
    saving any other option silently looks like clearing it."""
    from custom_components.eveus.config_flow import build_soc_step_schema

    schema = build_soc_step_schema(
        SimpleNamespace(states=SimpleNamespace(get=lambda entity_id: None)),
        defaults={CONF_EXTERNAL_SOC_ENTITY: CAR_SOC},
    )
    key = next(
        k for k in schema.schema
        if getattr(k, "schema", k) == CONF_EXTERNAL_SOC_ENTITY
    )

    assert key.description == {"suggested_value": CAR_SOC}


# ---------------------------------------------------------------------------
# A plug-in nobody saw: the charger was switched off over the unplug
# ---------------------------------------------------------------------------

def test_a_plug_in_unseen_while_the_charger_was_off_seeds_again() -> None:
    """Powered off between charges, the unplug is never polled. The session
    clock starting over proves the new plug-in, so the car's reading is used."""
    entity, updater, _ = _build(car_soc=40, capacity=60, correction=0, seed=20)
    _poll(entity, updater, 3, session_time=60)
    _poll(entity, updater, 4, session_energy=0.0, session_time=120)
    _poll(entity, updater, 4, session_energy=6.0, session_time=7200)
    assert entity.native_value == 40

    _poll(entity, updater, 5, session_energy=6.0, session_time=9000, success=False)
    entity.hass = HelperHass({CAR_SOC: 50})
    _poll(entity, updater, 4, session_energy=0.3, session_time=120)

    assert entity.native_value == pytest.approx(50 - 0.3 / 60 * 100)


def test_a_restart_in_between_still_sees_the_clock_start_over(monkeypatch) -> None:
    entity, updater, _ = _build(car_soc=50, capacity=60, correction=0, seed=40)
    updater.data = {"state": 4, "sessionEnergy": 0.3, "sessionTime": 120}
    _reload(entity, monkeypatch, restored_value=40, seeded=True, session_time=7200)
    _poll(entity, updater, 4, session_energy=0.3, session_time=120)

    assert entity.native_value == pytest.approx(50 - 0.3 / 60 * 100)


def test_a_running_session_clock_through_pauses_stays_one_cycle() -> None:
    entity, updater, _ = _build(car_soc=40, capacity=60, correction=0, seed=20)
    _poll(entity, updater, 4, session_energy=1.0, session_time=600)
    entity.hass = HelperHass({CAR_SOC: 60})
    for state, clock in [(6, 900), (3, 1200), (5, 1500), (4, 1800)]:
        _poll(entity, updater, state, session_energy=2.0, session_time=clock)

    assert entity.native_value == pytest.approx(40 - 1.0 / 60 * 100)


def test_the_session_clock_is_stored_with_the_seeded_flag() -> None:
    entity, updater, _ = _build(car_soc=55, seed=20)
    _poll(entity, updater, 4, session_time=4321)

    assert entity.extra_restore_state_data.as_dict()["session_time"] == 4321


@pytest.mark.parametrize("stored", [True, -1, "120", 1e12, None])
def test_an_unusable_stored_session_clock_is_ignored(monkeypatch, stored) -> None:
    entity, updater, _ = _build(car_soc=55, seed=42)
    updater.data = {"state": 4, "sessionEnergy": 10.0, "sessionTime": 30}
    _reload(entity, monkeypatch, restored_value=42, seeded=True, session_time=stored)
    _poll(entity, updater, 4, session_energy=10.0, session_time=30)

    assert entity.native_value == 42


# ---------------------------------------------------------------------------
# A charger restart with the car still plugged in (live 04-05.12: REVE reboots
# zeroed the session meter and SOC fell from 64 % back to Initial SOC 30 %)
# ---------------------------------------------------------------------------

def _overnight(entity, updater):
    """Initial 30 %, 28.74 kWh charged, the schedule window closed."""
    _poll(entity, updater, 4, session_energy=0.0, session_time=60)
    _poll(entity, updater, 4, session_energy=28.74, session_time=30000)
    _poll(entity, updater, 5, session_energy=28.74, session_time=33000)


def _carried(initial=30.0, energy=28.74):
    return initial + energy * (1 - 10.5 / 100) / 75 * 100


def _manual(**kw):
    return _build(external=None, capacity=75, correction=10.5, seed=30, **kw)


def test_a_charger_restart_carries_the_estimate_into_initial_soc() -> None:
    entity, updater, calc = _manual()
    _overnight(entity, updater)
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == pytest.approx(_carried(), abs=0.05)
    assert calc.initial_soc == entity.native_value
    assert calc.last_seed == {
        "seeded": False,
        "detail": "carried over a charger restart: 30% + 28.74 kWh",
    }


def test_a_restart_behind_an_outage_carries_the_estimate() -> None:
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    _poll(entity, updater, 4, session_energy=28.74, session_time=33600, success=False)
    _poll(entity, updater, 4, session_energy=1.1, session_time=1800)

    assert entity.native_value == pytest.approx(_carried(), abs=0.05)


def test_a_clock_restart_with_the_meter_running_on_carries_nothing() -> None:
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    _poll(entity, updater, 4, session_energy=28.9, session_time=10)

    assert entity.native_value == 30


def test_a_falling_meter_without_a_clock_restart_carries_nothing() -> None:
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    _poll(entity, updater, 4, session_energy=20.0, session_time=33100)

    assert entity.native_value == 30


def test_an_unplug_forgets_the_energy_of_the_last_session() -> None:
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    _poll(entity, updater, 2, session_energy=28.74, session_time=33100)
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == 30


def test_a_value_set_while_the_charger_was_unreachable_is_kept() -> None:
    """Away mode: the charger is switched off, the car comes back with another
    SOC and the user sets it before the charger answers again."""
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    asyncio.run(entity.async_set_native_value(45))
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == 45


def test_a_correction_made_mid_session_is_carried_too() -> None:
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    asyncio.run(entity.async_set_native_value(28))
    _poll(entity, updater, 5, session_energy=28.74, session_time=33300)
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == pytest.approx(_carried(28), abs=0.05)


def test_an_unmeasured_first_poll_after_the_restart_waits_for_a_measured_one() -> None:
    """REVE's /main fallback holds the old session energy while the clock is new."""
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    updater.session_energy_measured = False
    _poll(entity, updater, 3, session_energy=28.74, session_time=10)
    assert entity.native_value == 30
    updater.session_energy_measured = True
    _poll(entity, updater, 3, session_energy=0.0, session_time=40)

    assert entity.native_value == pytest.approx(_carried(), abs=0.05)


def test_the_carried_estimate_never_exceeds_a_full_battery() -> None:
    entity, updater, _ = _manual()
    _poll(entity, updater, 4, session_energy=80.0, session_time=60000)
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == 100


def test_the_session_energy_is_stored_and_survives_a_restart(monkeypatch) -> None:
    entity, updater, _ = _manual()
    _overnight(entity, updater)
    assert entity.extra_restore_state_data.as_dict()["session_energy"] == 28.74

    again, updater, _ = _manual()
    updater.data = {"state": 3, "sessionEnergy": 0.0, "sessionTime": 10}
    _reload(again, monkeypatch, restored_value=30, seeded=True, session_time=33000, session_energy=28.74)

    assert again.native_value == pytest.approx(_carried(), abs=0.05)


@pytest.mark.parametrize("stored", [True, -1, "28.74", float("nan"), float("inf"), None])
def test_an_unusable_stored_session_energy_carries_nothing(monkeypatch, stored) -> None:
    entity, updater, _ = _manual()
    updater.data = {"state": 3, "sessionEnergy": 0.0, "sessionTime": 10}
    _reload(entity, monkeypatch, restored_value=30, seeded=True, session_time=33000, session_energy=stored)

    assert entity.native_value == 30


def test_with_a_car_sensor_the_carried_value_yields_to_the_car_reading() -> None:
    entity, updater, _ = _build(car_soc=30, capacity=75, correction=10.5, seed=30)
    _overnight(entity, updater)
    entity.hass = HelperHass({CAR_SOC: 66})
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)
    assert entity.native_value == pytest.approx(_carried(), abs=0.05)
    _poll(entity, updater, 4, session_energy=0.0, session_time=70)

    assert entity.native_value == 66


def test_the_carried_value_is_rounded_to_a_tenth() -> None:
    entity, updater, _ = _manual()
    _poll(entity, updater, 4, session_energy=10.0, session_time=3600)
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == 41.9  # 30 + 11.933...


def test_the_correction_is_a_percentage_of_the_energy() -> None:
    entity, updater, _ = _build(external=None, capacity=50, correction=20, seed=10)
    _poll(entity, updater, 4, session_energy=50.0, session_time=3600)
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == 90  # 10 + 50 kWh x 0.8 on 50 kWh


def test_a_zero_correction_carries_all_the_energy() -> None:
    entity, updater, _ = _build(external=None, capacity=50, correction=0, seed=30)
    _poll(entity, updater, 4, session_energy=10.0, session_time=3600)
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == 50


def test_an_equal_meter_after_the_restart_carries_nothing() -> None:
    entity, updater, _ = _manual()
    _poll(entity, updater, 4, session_energy=5.0, session_time=3600)
    _poll(entity, updater, 3, session_energy=5.0, session_time=10)

    assert entity.native_value == 30


@pytest.mark.parametrize(
    ("capacity", "correction", "initial"),
    [(None, 10.5, 30), (0, 10.5, 30), (75, 100, 30), (75, 101, 30), (75, -1, 30), (75, 10.5, None)],
)
def test_unusable_soc_inputs_carry_nothing(capacity, correction, initial) -> None:
    entity, updater, calc = _manual()
    _overnight(entity, updater)
    calc.battery_capacity = capacity
    calc.soc_correction_raw = correction
    entity._attr_native_value = initial
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == initial
    assert calc.last_seed == {}


@pytest.mark.parametrize(
    ("stored", "restored"),
    [(0, 0.0), (0.5, 0.5), (number_module.MAX_ENERGY_KWH, number_module.MAX_ENERGY_KWH),
     (number_module.MAX_ENERGY_KWH + 0.5, None)],
)
def test_the_stored_session_energy_bounds(monkeypatch, stored, restored) -> None:
    entity, updater, _ = _manual()
    updater.data = {"state": 3}  # no meter reading yet: the restored one stays
    _reload(entity, monkeypatch, restored_value=30, seeded=True, session_time=33000, session_energy=stored)

    assert entity.extra_restore_state_data.as_dict()["session_energy"] == restored


def test_a_clock_restart_before_any_measured_energy_carries_nothing() -> None:
    """REVE's /main fallback at startup: the clock is seen before any measured energy."""
    entity, updater, _ = _manual()
    updater.session_energy_measured = False
    _poll(entity, updater, 3, session_energy=28.74, session_time=33000)
    updater.session_energy_measured = True
    _poll(entity, updater, 3, session_energy=0.0, session_time=10)

    assert entity.native_value == 30


def test_a_restored_energy_without_a_restored_clock_carries_nothing(monkeypatch) -> None:
    entity, updater, _ = _manual()
    updater.data = {"state": 3, "sessionEnergy": 0.0, "sessionTime": 10}
    _reload(entity, monkeypatch, restored_value=30, seeded=True, session_energy=28.74)

    assert entity.native_value == 30


def test_energy_from_before_a_power_cut_is_carried_once_when_the_lifetime_meter_is_late() -> None:
    """The clock shows the restart first, the lifetime meter a few polls later."""
    entity, updater, _ = _build(external=None, capacity=50, correction=0, seed=20)
    for reading in (
        {"sessionTime": 900, "sessionEnergy": 2.0, "totalEnergy": 102.0},
        {"sessionTime": 5, "sessionEnergy": 0.0},
        {"sessionTime": 35, "sessionEnergy": 0.1, "totalEnergy": 102.1},
    ):
        updater.data = {"state": 4, **reading}
        updater.last_update_success = True
        entity._handle_coordinator_update()
        # As after a crash of Home Assistant: no reading confirmed it yet.
        entity._session_start.restore(entity._session_start.counter)
    assert entity.native_value == 24


@pytest.mark.parametrize(("reading", "initial"), [(70, 72.0), (80, 77.0)], ids=["asleep", "read again"])
def test_a_long_outage_with_a_power_cut_keeps_the_energy_before_it(monkeypatch, reading, initial):
    """The new session's clock is past the old one and its start is long ago.

    A car that still shows its old level has slept since: that level is not
    today's. One that shows another level is read, less what this session took.
    """
    entity, updater, _ = _build(car_soc=70, capacity=50, correction=0, seed=70)
    updater.last_update_success = True
    now = 10_000.0
    monkeypatch.setattr(session_start, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: now))

    def poll(clock, energy, counter):
        updater.data = {
            "state": 4, "sessionTime": clock, "sessionEnergy": energy,
            "IEM1": counter, "totalEnergy": counter + 100, "powerMeas": 3000,
        }
        entity._handle_coordinator_update()

    poll(0, 0, 100)
    now += 1200
    poll(1200, 1, 101)
    entity.hass = HelperHass({CAR_SOC: reading})
    now += 6000
    poll(1800, 1.5, 102.5)

    assert entity.native_value == pytest.approx(initial)
