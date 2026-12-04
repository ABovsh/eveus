"""REVE schedules for the card: all of them, and their days of the week.

REVE keeps up to eight schedules, each with its days of the week; Home
Assistant has entities for the first two only, and none for the days. The card
asks for the schedules over a WebSocket command — nothing is published, so the
recorder writes nothing for it — and changes a schedule's days through the
same full-list ``scheduleV2`` write the time and current entities use.
"""
from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import custom_components.eveus as eveus
from custom_components.eveus import reve
from custom_components.eveus.const import DOMAIN
from custom_components.eveus.reve import ReveCommandUnsupported, apply_schedule_command
from test_reve_firmware import _Charger, _classic_main, _clock, _reve_main, _updater


def _items() -> list[dict[str, Any]]:
    return [
        {"name": "Night", "start": 1380, "end": 420, "weekdays": list(range(7)),
         "enabled": True, "value": 16, "currentLimitEnabled": True},
        {"name": "", "start": 540, "end": 1080, "weekdays": [1, 2, 3, 4, 5],
         "enabled": False, "value": 10, "currentLimitEnabled": False},
    ]


# ---------------------------------------------------------------------------
# The write
# ---------------------------------------------------------------------------


def test_a_schedules_days_change_alone() -> None:
    items = _items()
    updated = apply_schedule_command(items, "sh2Weekdays", [6, 0, 6])
    assert updated[1]["weekdays"] == [0, 6]
    assert {k: v for k, v in updated[1].items() if k != "weekdays"} == {
        k: v for k, v in items[1].items() if k != "weekdays"
    }
    assert updated[0] == items[0]
    assert items[1]["weekdays"] == [1, 2, 3, 4, 5]  # the read list is not touched


@pytest.mark.parametrize("value", [[], [7], [-1], "1,2", [True], 5])
def test_impossible_days_are_refused(value: Any) -> None:
    with pytest.raises(ValueError):
        apply_schedule_command(_items(), "sh1Weekdays", value)


def test_days_of_a_schedule_that_does_not_exist_are_refused() -> None:
    with pytest.raises(ReveCommandUnsupported):
        apply_schedule_command(_items()[:1], "sh2Weekdays", [1])


def test_the_days_go_to_the_charger_as_the_whole_schedule_list(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.calls.clear()

    assert asyncio.run(updater._command_manager.send_command("sh1Weekdays", [1, 3, 5])) is True

    mutations = [
        body["variables"]["input"] for path, body in charger.calls
        if path == "/graphql" and body["query"].lstrip().startswith("mutation")
    ]
    assert len(mutations) == 1
    written = mutations[0]["scheduleV2"]
    assert written[0]["weekdays"] == [1, 3, 5]
    assert written[1] == charger.schedules[1]
    assert updater.reve_schedules()[0]["weekdays"] == [1, 3, 5]


# ---------------------------------------------------------------------------
# What the card reads
# ---------------------------------------------------------------------------


def test_every_schedule_is_offered_to_the_card(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    third = {**copy.deepcopy(charger.schedules[0]), "name": "Weekend", "weekdays": [0, 6]}
    charger.schedules.append(third)
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    now[0] += 42

    card = updater.reve_card_schedules()

    assert card["reve"] is True
    assert card["read_age_seconds"] == 42
    assert [item["name"] for item in card["schedules"]][2] == "Weekend"
    assert card["schedules"][2] == {
        "name": "Weekend", "start": third["start"], "end": third["end"],
        "weekdays": [0, 6], "enabled": third["enabled"],
        "current_limit": third["value"] if third["currentLimitEnabled"] else None,
        "set": True,
    }


@pytest.mark.parametrize(
    ("enabled", "start", "end", "expected"),
    [(False, 0, 0, False), (True, 0, 0, True), (False, 600, 720, True)],
)
def test_a_schedule_counts_as_set_when_on_or_given_a_window(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, start: int, end: int, expected: bool,
) -> None:
    charger = _Charger(_reve_main())
    charger.schedules.append({**copy.deepcopy(charger.schedules[0]), "enabled": enabled, "start": start, "end": end})
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    assert updater.reve_card_schedules()["schedules"][2]["set"] is expected


def test_every_rate_is_offered_with_whether_it_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    charger.rates = {"base": 4.32, "rates": [
        {"name": "Night", "start": 1380, "end": 420, "weekdays": [0, 1, 2, 3, 4, 5, 6], "enabled": True, "value": 2.16},
        {"name": "Rate 2", "start": 0, "end": 0, "weekdays": [0, 1, 2, 3, 4, 5, 6], "enabled": False, "value": 0},
        {"name": "Peak", "start": 480, "end": 660, "weekdays": [1, 2, 3, 4, 5], "enabled": False, "value": 6.5},
    ]}
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())

    card = updater.reve_card_schedules()

    assert card["base_rate"] == 4.32
    assert [(rate["name"], rate["set"]) for rate in card["rates"]] == [("Night", True), ("Rate 2", False), ("Peak", True)]
    assert card["rates"][0] == {
        "name": "Night", "start": 1380, "end": 420, "weekdays": [0, 1, 2, 3, 4, 5, 6],
        "enabled": True, "price": 2.16, "set": True,
    }


def test_classic_firmware_offers_no_schedules(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_classic_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    assert updater.reve_card_schedules() == {"reve": False}
    assert updater.reve_schedules() is None


def test_schedules_no_longer_read_are_not_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _clock(monkeypatch)
    charger = _Charger(_reve_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    charger.graphql_status = 500
    now[0] += reve.EXTRAS_MAX_AGE_SECONDS + 1
    asyncio.run(updater._async_update_data())
    assert updater.reve_card_schedules()["schedules"] == []
    assert updater.reve_card_schedules()["rates"] == []


# ---------------------------------------------------------------------------
# The WebSocket commands
# ---------------------------------------------------------------------------


def _ws_hass(updaters: dict[str, Any]) -> Any:
    entries = [
        SimpleNamespace(entry_id=entry_id, runtime_data=SimpleNamespace(updater=updater))
        for entry_id, updater in updaters.items()
    ]
    return SimpleNamespace(config_entries=SimpleNamespace(
        async_entries=lambda domain: entries if domain == DOMAIN else []
    ))


def _devices(mapping: dict[str, str]):
    registry = SimpleNamespace(async_get=lambda device_id: (
        SimpleNamespace(config_entries={mapping[device_id]}) if device_id in mapping else None
    ))
    return patch.object(eveus.dr, "async_get", return_value=registry)


def test_the_card_reads_the_schedules_of_its_charger(monkeypatch: pytest.MonkeyPatch) -> None:
    first = SimpleNamespace(reve_card_schedules=lambda: {"reve": False})
    second = SimpleNamespace(reve_card_schedules=lambda: {"reve": True, "schedules": [], "read_age_seconds": 3})
    connection = MagicMock()
    with _devices({"dev2": "e2"}):
        eveus._ws_reve_schedules(
            _ws_hass({"e1": first, "e2": second}), connection,
            {"id": 5, "type": "eveus/reve_schedules", "device_id": "dev2"},
        )
    connection.send_result.assert_called_once_with(5, {"reve": True, "schedules": [], "read_age_seconds": 3})


def test_an_unknown_charger_is_an_error() -> None:
    connection = MagicMock()
    with _devices({}):
        eveus._ws_reve_schedules(_ws_hass({}), connection, {"id": 5, "type": "eveus/reve_schedules"})
    connection.send_error.assert_called_once()
    assert connection.send_error.call_args[0][1] == "not_found"


def _weekdays(updater: Any, **msg: Any) -> MagicMock:
    connection = MagicMock()
    with _devices({}):
        asyncio.run(eveus._async_reve_schedule_weekdays(
            _ws_hass({"e1": updater}), connection,
            {"id": 9, "type": "eveus/reve_schedule_weekdays", "schedule": 2,
             **({} if "weekday" in msg or "weekdays" in msg else {"weekdays": [5, 1]}), **msg},
        ))
    return connection


def _fake_updater(*, family: str = "reve", ok: bool = True, failure: str | None = None) -> Any:
    sent: list[tuple[str, Any]] = []

    async def send_command(command: str, value: Any) -> bool:
        sent.append((command, value))
        return ok

    return SimpleNamespace(firmware_family=family, send_command=send_command,
                           last_command_failure=failure, sent=sent)


def test_the_card_sets_a_schedules_days() -> None:
    updater = _fake_updater()
    connection = _weekdays(updater)
    assert updater.sent == [("sh2Weekdays", [1, 5])]
    connection.send_result.assert_called_once_with(9, {"weekdays": [1, 5]})


@pytest.mark.parametrize("device_number", [1, 2])
@pytest.mark.parametrize("allowed", [False, True])
def test_weekdays_respect_control_permission_for_the_selected_schedule(
    device_number: int, allowed: bool,
) -> None:
    """A read-only or other-device account cannot bypass entity service permissions."""
    from homeassistant.auth.permissions.const import POLICY_CONTROL

    updater = _fake_updater()
    updater.device_number = device_number
    connection = MagicMock()
    connection.user.permissions.access_all_entities.return_value = False
    connection.user.permissions.check_entity.side_effect = (
        lambda entity_id, policy: allowed
        and entity_id == "switch.renamed_second_schedule" and policy == POLICY_CONTROL
    )
    registry = MagicMock()
    registry.async_get_entity_id.return_value = "switch.renamed_second_schedule"
    hass = _ws_hass({"e1": updater})
    with _devices({}), patch.object(eveus.er, "async_get", return_value=registry) as get_registry:
        asyncio.run(eveus._async_reve_schedule_weekdays(
            hass, connection,
            {"id": 9, "type": "eveus/reve_schedule_weekdays", "schedule": 2, "weekdays": [1]},
        ))
    connection.user.permissions.access_all_entities.assert_called_once_with(POLICY_CONTROL)
    get_registry.assert_called_once_with(hass)
    if not allowed:
        assert updater.sent == []
    suffix = "" if device_number == 1 else str(device_number)
    registry.async_get_entity_id.assert_called_once_with(
        "switch", DOMAIN, f"eveus{suffix}_schedule_2_enabled"
    )
    connection.user.permissions.check_entity.assert_called_once_with(
        "switch.renamed_second_schedule", POLICY_CONTROL
    )
    if allowed:
        assert updater.sent == [("sh2Weekdays", [1])]
        connection.send_result.assert_called_once_with(9, {"weekdays": [1]})
    else:
        assert updater.sent == []
        connection.send_error.assert_called_once_with(9, "unauthorized", "Unauthorized")
        connection.send_result.assert_not_called()


def test_days_are_refused_on_classic_firmware_without_a_write() -> None:
    updater = _fake_updater(family="classic")
    connection = _weekdays(updater)
    assert updater.sent == []
    assert connection.send_error.call_args[0][1] == "not_supported"


def test_weekdays_cannot_be_written_when_the_authorization_entity_is_missing() -> None:
    updater = _fake_updater()
    updater.device_number = 1
    connection = MagicMock()
    connection.user.permissions.access_all_entities.return_value = False
    registry = MagicMock()
    registry.async_get_entity_id.return_value = None
    with _devices({}), patch.object(eveus.er, "async_get", return_value=registry):
        asyncio.run(eveus._async_reve_schedule_weekdays(
            _ws_hass({"e1": updater}), connection,
            {"id": 19, "type": "eveus/reve_schedule_weekdays", "schedule": 1, "weekdays": [0]},
        ))
    assert updater.sent == []
    connection.send_error.assert_called_once_with(19, "unauthorized", "Unauthorized")
    connection.user.permissions.check_entity.assert_not_called()


def test_no_day_at_all_is_refused_without_a_write() -> None:
    updater = _fake_updater()
    connection = _weekdays(updater, weekdays=[])
    assert updater.sent == []
    assert connection.send_error.call_args[0][1] == "invalid_format"


def test_a_failed_write_says_why() -> None:
    connection = _weekdays(_fake_updater(ok=False, failure="reve_not_answering"))
    code, message = connection.send_error.call_args[0][1:3]
    assert code == "failed"
    assert "REVE interface is not answering" in message

    connection = _weekdays(_fake_updater(ok=False))
    assert "did not accept" in connection.send_error.call_args[0][2]


def test_the_commands_are_registered_at_setup() -> None:
    hass = MagicMock()
    hass.is_running = False
    with patch.object(eveus.websocket_api, "async_register_command") as register:
        asyncio.run(eveus.async_setup(hass, {}))
    registered = [call.args[1] for call in register.call_args_list]
    assert eveus._ws_reve_schedules in registered
    assert eveus._ws_reve_schedule_weekdays in registered


# ---------------------------------------------------------------------------
# The exact answers the card receives (ids, codes, texts, which charger)
# ---------------------------------------------------------------------------


def test_the_days_command_answers_with_the_exact_texts_and_request_id() -> None:
    unknown = MagicMock()
    with _devices({}):
        asyncio.run(eveus._async_reve_schedule_weekdays(
            _ws_hass({}), unknown, {"id": 9, "type": "eveus/reve_schedule_weekdays", "schedule": 1, "weekdays": [1]},
        ))
    unknown.send_error.assert_called_once_with(9, "not_found", "No Eveus charger found")

    classic = _weekdays(_fake_updater(family="classic"))
    classic.send_error.assert_called_once_with(9, "not_supported", "Only REVE schedules have days of the week")

    empty = _weekdays(_fake_updater(), weekdays=[])
    empty.send_error.assert_called_once_with(9, "invalid_format", "A schedule needs at least one day")

    refused = _weekdays(_fake_updater(ok=False))
    refused.send_error.assert_called_once_with(9, "failed", "The charger did not accept the days")


def test_the_days_command_writes_to_the_charger_the_card_names() -> None:
    first, second = _fake_updater(), _fake_updater()
    connection = MagicMock()
    with _devices({"dev2": "e2"}):
        asyncio.run(eveus._async_reve_schedule_weekdays(
            _ws_hass({"e1": first, "e2": second}), connection,
            {"id": 3, "type": "eveus/reve_schedule_weekdays", "device_id": "dev2", "schedule": 1, "weekdays": [2, 2, 0]},
        ))
    assert first.sent == []
    assert second.sent == [("sh1Weekdays", [0, 2])]
    connection.send_result.assert_called_once_with(3, {"weekdays": [0, 2]})


class _NewDevice:
    """A DeviceEntry of a Home Assistant that has ``config_entry_id``: reading
    ``config_entries`` is deprecated there and stops working in 2027.10."""

    def __init__(self, entry_id: str) -> None:
        self.config_entry_id = entry_id

    @property
    def config_entries(self) -> set[str]:
        raise AssertionError("DeviceEntry.config_entries is deprecated")


def _registry(device: Any):
    registry = SimpleNamespace(async_get=lambda device_id: device)
    return patch.object(eveus.dr, "async_get", return_value=registry)


def test_a_device_with_one_config_entry_id_finds_its_charger_without_the_deprecated_set() -> None:
    first = SimpleNamespace(reve_card_schedules=lambda: {"reve": False})
    second = SimpleNamespace(reve_card_schedules=lambda: {"reve": True, "read_age_seconds": 3})
    connection = MagicMock()
    with _registry(_NewDevice("e2")):
        eveus._ws_reve_schedules(
            _ws_hass({"e1": first, "e2": second}), connection,
            {"id": 5, "type": "eveus/reve_schedules", "device_id": "dev2"},
        )
    connection.send_result.assert_called_once_with(5, {"reve": True, "read_age_seconds": 3})


def test_a_device_of_another_integration_entry_is_not_taken_for_a_charger() -> None:
    connection = MagicMock()
    with _registry(_NewDevice("somebody-else")):
        eveus._ws_reve_schedules(
            _ws_hass({"e1": SimpleNamespace(reve_card_schedules=lambda: {"reve": False})}), connection,
            {"id": 5, "type": "eveus/reve_schedules", "device_id": "dev9"},
        )
    assert connection.send_error.call_args[0][1] == "not_found"


@pytest.mark.parametrize("slot", [1.0, True])
def test_a_schedule_number_that_only_equals_a_slot_writes_that_slot(slot: Any) -> None:
    """The schema's ``In((1, 2))`` accepts 1.0 and True, which would name the
    command ``sh1.0Weekdays`` / ``shTrueWeekdays``: no GraphQL route, so a
    ``/pageEvent`` the REVE server may answer 200 and the card told it worked."""
    updater = _fake_updater()
    message = eveus._ws_reve_schedule_weekdays._ws_schema(
        {"id": 9, "type": "eveus/reve_schedule_weekdays", "schedule": slot, "weekdays": [1]}
    )
    connection = MagicMock()
    with _devices({}):
        asyncio.run(eveus._async_reve_schedule_weekdays(_ws_hass({"e1": updater}), connection, message))
    assert updater.sent == [("sh1Weekdays", [1])]


def test_a_rate_is_set_by_any_one_of_its_price_window_or_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    every_day = [0, 1, 2, 3, 4, 5, 6]
    charger.rates = {"base": 4.32, "rates": [
        {"name": "A", "start": 0, "end": 0, "weekdays": every_day, "enabled": False, "value": 0.5},
        {"name": "B", "start": 0, "end": 0, "weekdays": every_day, "enabled": True, "value": 0},
        {"name": "C", "start": 0, "end": 0, "weekdays": every_day, "enabled": False, "value": 0},
    ]}
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())

    rates = updater.reve_card_schedules()["rates"]

    assert [(rate["name"], rate["set"]) for rate in rates] == [("A", True), ("B", True), ("C", False)]


def test_a_current_limit_the_schedule_does_not_use_is_not_offered(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    charger.schedules[0] = {**charger.schedules[0], "currentLimitEnabled": False, "value": 12}
    charger.schedules[1] = {**charger.schedules[1], "currentLimitEnabled": True, "value": 9}
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())

    first, second = updater.reve_card_schedules()["schedules"][:2]

    assert first["current_limit"] is None
    assert second["current_limit"] == 9


# ---------------------------------------------------------------------------
# Audit 2026-11-12 #08: the schedule read honours entity READ permission.
# ---------------------------------------------------------------------------

def _read_connection(readable: set[str]) -> MagicMock:
    from homeassistant.auth.permissions.const import POLICY_READ

    connection = MagicMock()
    connection.user.permissions.access_all_entities.side_effect = lambda policy: False
    connection.user.permissions.check_entity.side_effect = (
        lambda entity_id, policy: policy == POLICY_READ and entity_id in readable
    )
    return connection


def _schedule_registry() -> MagicMock:
    registry = MagicMock()
    registry.async_get_entity_id.side_effect = (
        lambda platform, domain, unique_id: f"{platform}.renamed_{unique_id}"
    )
    return registry


@pytest.mark.parametrize(
    ("readable", "allowed"),
    [
        (set(), False),
        ({"switch.renamed_eveus2_schedule_1_enabled"}, False),
        ({"switch.renamed_eveus2_schedule_1_enabled", "switch.renamed_eveus2_schedule_2_enabled"}, True),
    ],
)
def test_schedule_reads_require_entity_read_permission(readable: set[str], allowed: bool) -> None:
    payload = {"reve": True, "schedules": [{"name": "Private"}], "base_rate": 4.32}
    updater = SimpleNamespace(device_number=2, reve_card_schedules=lambda: payload)
    connection = _read_connection(readable)
    with _devices({}), patch.object(eveus.er, "async_get", return_value=_schedule_registry()):
        eveus._ws_reve_schedules(_ws_hass({"e1": updater}), connection, {"id": 5, "type": "eveus/reve_schedules"})
    if allowed:
        connection.send_result.assert_called_once_with(5, payload)
    else:
        connection.send_result.assert_not_called()
        connection.send_error.assert_called_once_with(5, "unauthorized", "Unauthorized")


# ---------------------------------------------------------------------------
# F002: the card sends one changed day, applied to the list read right before the write
# ---------------------------------------------------------------------------


def test_a_single_day_is_applied_to_the_list_that_was_just_read() -> None:
    items = _items()
    assert apply_schedule_command(items, "sh2Weekdays", reve.WeekdayChange(6, True))[1]["weekdays"] == [1, 2, 3, 4, 5, 6]
    assert apply_schedule_command(items, "sh2Weekdays", reve.WeekdayChange(3, False))[1]["weekdays"] == [1, 2, 4, 5]
    assert apply_schedule_command(items, "sh2Weekdays", reve.WeekdayChange(3, True))[1]["weekdays"] == [1, 2, 3, 4, 5]
    assert items[1]["weekdays"] == [1, 2, 3, 4, 5]


def test_a_single_day_cannot_empty_a_schedule_or_be_out_of_range() -> None:
    items = _items()
    items[1]["weekdays"] = [3]
    with pytest.raises(ValueError):
        apply_schedule_command(items, "sh2Weekdays", reve.WeekdayChange(3, False))
    for day in (7, -1, True):
        with pytest.raises(ValueError):
            apply_schedule_command(_items(), "sh1Weekdays", reve.WeekdayChange(day, True))


def test_days_changed_in_the_app_meanwhile_survive_a_card_tap(monkeypatch: pytest.MonkeyPatch) -> None:
    charger = _Charger(_reve_main())
    updater = _updater(monkeypatch, charger)
    asyncio.run(updater._async_update_data())
    # The card (and the integration's cache) still show every day; the app has just changed them.
    charger.schedules[0]["weekdays"] = [1, 2]
    assert asyncio.run(updater._command_manager.send_command("sh1Weekdays", reve.WeekdayChange(5, True))) is True
    assert charger.schedules[0]["weekdays"] == [1, 2, 5]
    assert updater.reve_schedules()[0]["weekdays"] == [1, 2, 5]


def test_the_card_sends_one_day_and_hears_the_days_the_charger_now_has() -> None:
    updater = _fake_updater()
    updater.reve_schedules = lambda: ({"weekdays": [0]}, {"weekdays": [1, 2, 5]})
    connection = _weekdays(updater, weekday=5, on=True)
    assert updater.sent == [("sh2Weekdays", reve.WeekdayChange(5, True))]
    connection.send_result.assert_called_once_with(9, {"weekdays": [1, 2, 5]})


@pytest.mark.parametrize("schedules", [(), ({"weekdays": [0]},)])
def test_a_written_day_whose_schedule_cannot_be_read_back_names_no_days(schedules) -> None:
    # The write went through, but the settings read is too old to stand (or
    # has no such schedule): an empty list would wipe the card's days.
    updater = _fake_updater()
    updater.reve_schedules = lambda: schedules
    connection = _weekdays(updater, weekday=5, on=True)
    assert updater.sent == [("sh2Weekdays", reve.WeekdayChange(5, True))]
    connection.send_result.assert_called_once_with(9, {})


def test_the_days_command_schema_is_a_plain_mapping() -> None:
    # Home Assistant 2026.10 builds the message schema from a dict: a wrapped
    # validator (vol.All) breaks the integration's import there.
    schema = eveus._ws_reve_schedule_weekdays._ws_schema
    base = {"id": 1, "type": "eveus/reve_schedule_weekdays", "schedule": 1}
    schema({**base, "weekdays": [1]})
    schema({**base, "weekday": 3, "on": True})
    with pytest.raises(Exception):
        schema({**base, "weekday": 7, "on": True})


@pytest.mark.parametrize(
    "msg",
    [{}, {"weekdays": [1], "weekday": 3, "on": True}, {"weekday": 3}, {"on": True}],
)
def test_the_days_command_takes_the_whole_set_or_one_day_not_both_or_neither(msg) -> None:
    updater = _fake_updater()
    connection = _weekdays(updater, **({"weekdays": []} if not msg else msg))
    assert updater.sent == []
    assert connection.send_error.call_args[0][1] == "invalid_format"
