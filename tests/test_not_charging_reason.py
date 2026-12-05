"""Tests for the Not Charging Reason diagnostic sensor."""
from __future__ import annotations

import pytest

from conftest import EveusTestUpdater, spec_value_fn
from custom_components.eveus.sensor_definitions import (
    NOT_CHARGING_REASON_OPTIONS,
    get_error_state,
    get_not_charging_reason,
    get_not_charging_reason_attrs,
)

# Modern firmware always sends verFWMain — the marker that tells the substate
# codes apart from firmware 1.x, whose substates mean something else.
_MODERN = {"verFWMain": "GRM070A-R3.05.4 "}


def _modern(**payload) -> EveusTestUpdater:
    return EveusTestUpdater({**_MODERN, **payload})


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"state": 4, "subState": 0}, "Charging"),
        ({"state": 0, "subState": 0}, "Starting Up"),
        ({"state": 1, "subState": 0}, "Starting Up"),
        ({"state": 2, "subState": 0}, "Cable Not Connected"),
        ({"state": 5, "subState": 0}, "Charge Complete"),
        ({"state": 7, "subState": 5}, "Error"),
        # state 3 Connected / 6 Paused: subState explains why
        ({"state": 3, "subState": 1}, "Stopped by User"),
        ({"state": 3, "subState": 2}, "Energy Limit Reached"),
        ({"state": 3, "subState": 3}, "Time Limit Reached"),
        ({"state": 3, "subState": 4}, "Cost Limit Reached"),
        ({"state": 3, "subState": 5}, "Waiting for Schedule"),
        ({"state": 3, "subState": 6}, "Schedule Energy Limit Reached"),
        ({"state": 3, "subState": 7}, "Waiting for Schedule"),
        ({"state": 3, "subState": 8}, "Schedule Energy Limit Reached"),
        ({"state": 3, "subState": 9}, "Waiting for Activation"),
        ({"state": 3, "subState": 10}, "Paused by Adaptive Mode"),
        ({"state": 3, "subState": 0}, "Waiting for Car"),
        ({"state": 6, "subState": 0}, "Paused"),
        ({"state": 20, "subState": 0}, "Unknown"),  # fw 1.x stray state
    ],
)
def test_reason_mapping(payload, expected):
    assert get_not_charging_reason(_modern(**payload), None) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # REVE's Stop holds the charger in subState 9; classic firmware's Stop
        # reads subState 1. Either way the user's Stop is what holds it.
        ({"state": 5, "subState": 9, "evseEnabled": 1}, "Stopped by User"),
        ({"state": 3, "subState": 9, "evseEnabled": 1}, "Stopped by User"),
        ({"state": 5, "subState": 9, "evseEnabled": 0}, "Waiting for Activation"),
        ({"state": 3, "subState": 1, "evseEnabled": 1}, "Stopped by User"),
    ],
)
def test_a_charger_held_while_stop_is_on_is_stopped_by_user(payload, expected):
    assert get_not_charging_reason(_modern(**payload), None) == expected


def test_reason_none_without_state():
    assert get_not_charging_reason(_modern(), None) is None


@pytest.mark.parametrize("state", [3, 6])
@pytest.mark.parametrize("substate", [11, 12, 99])
def test_unrecognized_substate_is_unknown_not_no_limits(state, substate):
    """A future firmware substate must not read as "nothing is holding it back".

    subState 0 genuinely means no limit is active. An unmapped non-zero code
    means some limit we cannot name IS active — reporting Waiting for Car or
    Paused there is a confident lie, the same mistake the state branch above
    already avoids by collapsing unmapped states to Unknown.
    """
    assert get_not_charging_reason(_modern(state=state, subState=substate), None) == "Unknown"


@pytest.mark.parametrize(("state", "expected"), [(3, "Waiting for Car"), (6, "Paused")])
def test_missing_substate_is_not_treated_as_an_unknown_code(state, expected):
    """A payload without the field is missing data, not an unrecognized code."""
    assert get_not_charging_reason(_modern(state=state), None) == expected


def test_every_reason_is_a_declared_option():
    """HA rejects ENUM writes outside the options list — the sets must match."""
    payloads = [
        {"state": s, "subState": sub} for s in range(8) for sub in range(13)
    ] + [{"state": 20, "subState": 0}, {"state": 3}, {"state": 6}]
    produced = {
        get_not_charging_reason(EveusTestUpdater(p), None)
        for p in payloads + [{**_MODERN, **p} for p in payloads]
    }
    produced.discard(None)
    assert produced <= set(NOT_CHARGING_REASON_OPTIONS)


def test_error_attrs_carry_error_name_and_suspend_errors():
    attrs = get_not_charging_reason_attrs(
        _modern(state=7, subState=5, suspendErrors=3), None
    )
    assert attrs == {"error": "Box Overheat", "suspend_errors": 3}


def test_attrs_empty_when_normal():
    attrs = get_not_charging_reason_attrs(
        _modern(state=4, subState=0, suspendErrors=0), None
    )
    assert attrs == {}


def test_spec_is_registered_enum():
    value_fn = spec_value_fn("not_charging_reason")
    assert value_fn(_modern(state=4, subState=0), None) == "Charging"


# =============================================================================
# Firmware 1.x (MCU_SW_version 151, GitHub issue #11)
# =============================================================================
#
# These payloads carry neither verFWMain nor its `firmware` alias — the same
# marker the coordinator uses to decide a payload needs legacy translation.
# Their substate codes are not the modern NORMAL_SUBSTATES/ERROR_STATES map,
# so the reason must come from the (already translated) device state alone
# rather than from a substate whose meaning is unknown.


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # States the coordinator translated before the sensor sees them.
        ({"state": 2, "subState": 1}, "Cable Not Connected"),  # legacy 20
        ({"state": 4, "subState": 3}, "Charging"),  # legacy 3 + power
        # Legacy 3 with no power stays 3: a plugged-in car that is not drawing.
        ({"state": 3, "subState": 1}, "Waiting for Car"),
        ({"state": 3, "subState": 9}, "Waiting for Car"),
        ({"state": 6, "subState": 2}, "Paused"),
        ({"state": 7, "subState": 5}, "Error"),
        # An untranslated legacy code must not borrow modern substate text.
        ({"state": 20, "subState": 1}, "Unknown"),
    ],
)
def test_legacy_firmware_reason_ignores_substate(payload, expected):
    assert get_not_charging_reason(EveusTestUpdater(payload), None) == expected


def test_legacy_firmware_attrs_omit_the_error_name():
    """A 1.x fault code is not an ERROR_STATES index — do not name it."""
    attrs = get_not_charging_reason_attrs(
        EveusTestUpdater({"state": 7, "subState": 5, "suspendErrors": 3}), None
    )
    assert attrs == {"suspend_errors": 3}


def test_firmware_alias_counts_as_modern():
    """Older-but-modern payloads send `firmware` instead of verFWMain."""
    updater = EveusTestUpdater({"firmware": "3.04", "state": 3, "subState": 1})
    assert get_not_charging_reason(updater, None) == "Stopped by User"


def test_a_degraded_modern_reply_keeps_the_detailed_reason():
    """The coordinator's sticky verdict wins over one marker-less payload.

    verFWMain is not a required field, so a modern charger can drop it on a
    partial reply. Falling back to the generic state-derived reason there
    would silently downgrade the sensor with no signal that it happened.
    """
    updater = EveusTestUpdater({"state": 3, "subState": 1})
    updater.is_modern_firmware = True
    assert get_not_charging_reason(updater, None) == "Stopped by User"
    assert get_not_charging_reason_attrs(
        EveusTestUpdater({"state": 7, "subState": 5}), None
    ) == {}


# =============================================================================
# External control (OCPP) — GitHub community report
# =============================================================================
#
# With OCPP enabled the charger only starts on a command from the backend or
# the vendor mobile app, so nothing HA does will begin a session. Verified on
# hardware: flipping ocppEnabled moves subState 0 <-> 9 immediately, with no
# cable connected and no backend transaction in flight.


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # The reported case: the charger sat in state 5 with subState 9, and
        # the reason read "Charge Complete" while the real blocker was OCPP.
        ({"state": 5, "subState": 9, "ocppEnabled": 1}, "Controlled by OCPP"),
        ({"state": 3, "subState": 9, "ocppEnabled": 1}, "Controlled by OCPP"),
        ({"state": 6, "subState": 0, "ocppEnabled": 1}, "Controlled by OCPP"),
        # Naming the external controller beats naming a limit: the limit
        # cannot be what is holding the session back if HA cannot start one.
        ({"state": 3, "subState": 1, "ocppEnabled": 1}, "Controlled by OCPP"),
    ],
)
def test_ocpp_control_is_named_before_the_state_derived_reason(payload, expected):
    assert get_not_charging_reason(_modern(**payload), None) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # Facts the user can see for themselves outrank the OCPP note.
        ({"state": 4, "subState": 0, "ocppEnabled": 1}, "Charging"),
        ({"state": 2, "subState": 9, "ocppEnabled": 1}, "Cable Not Connected"),
        ({"state": 7, "subState": 5, "ocppEnabled": 1}, "Error"),
        ({"state": 0, "subState": 9, "ocppEnabled": 1}, "Starting Up"),
        ({"state": 20, "subState": 9, "ocppEnabled": 1}, "Unknown"),
    ],
)
def test_ocpp_does_not_mask_what_the_charger_plainly_shows(payload, expected):
    assert get_not_charging_reason(_modern(**payload), None) == expected


@pytest.mark.parametrize("flag", [0, None])
def test_ocpp_reason_needs_the_flag_actually_set(flag):
    """A disabled or absent flag must not invent an external controller."""
    payload = {"state": 3, "subState": 1}
    if flag is not None:
        payload["ocppEnabled"] = flag
    assert get_not_charging_reason(_modern(**payload), None) == "Stopped by User"


def test_waiting_for_activation_survives_the_charge_complete_state():
    """state 5 must stop swallowing the substate that explains the hold.

    Firmware keeps subState alive in state 5 (observed: state 5 carrying
    subState 1 for a whole session), so returning "Charge Complete" without
    reading it hides the one code that says the charger is waiting to be
    activated — the exact value the reporter saw and could not act on.
    """
    assert (
        get_not_charging_reason(_modern(state=5, subState=9), None)
        == "Waiting for Activation"
    )


def test_a_normal_completion_still_reads_as_charge_complete():
    """subState 0 in state 5 is a charge the car ended itself."""
    assert get_not_charging_reason(_modern(state=5, subState=0), None) == "Charge Complete"


@pytest.mark.parametrize(
    ("substate", "expected"),
    [(1, "Stopped by User"), (2, "Energy Limit Reached"), (5, "Waiting for Schedule")],
)
def test_state_5_names_the_limit_that_stopped_the_charge(substate, expected):
    """Live 2026-09-26 07:01: a closing schedule window lands in state 5 + subState 5.

    With no completion seen in this state-5 stretch (a bare double has none),
    the substate is what stopped the charge.
    """
    assert get_not_charging_reason(_modern(state=5, subState=substate), None) == expected


def test_legacy_firmware_keeps_charge_complete_for_substate_9():
    """A 1.x substate 9 is not "waiting for activation" — do not read it."""
    assert (
        get_not_charging_reason(EveusTestUpdater({"state": 5, "subState": 9}), None)
        == "Charge Complete"
    )


def test_every_reason_is_a_declared_enum_option():
    assert "Controlled by OCPP" in NOT_CHARGING_REASON_OPTIONS


def test_error_substate_zero_is_the_only_code_that_names_no_error():
    """`substate not in (None, 0)` is a check on ZERO, and only on zero.

    subState 0 in the Error state is the contradictory "error with no fault
    code" case, which `get_charger_substate` already blanks — there is no name
    to report, so no `error` attribute is written. Every other code does name
    one. Testing the pair either side of the boundary is what separates this
    from a check on any other sentinel value: with the 0 swapped for a 1, the
    codeless error would name `ERROR_STATES[0]` and a real code 1 fault would
    go unnamed.
    """
    assert get_not_charging_reason_attrs(_modern(state=7, subState=0), None) == {}
    assert get_not_charging_reason_attrs(_modern(state=7, subState=1), None) == {
        "error": get_error_state(1)
    }


_REVE = {"verFWWifi": "REVE_PLUS_1.0.0", "verFWMain": "          2.4.0 "}


def _reve(**payload) -> EveusTestUpdater:
    updater = EveusTestUpdater({**_REVE, **payload})
    updater.firmware_family = "reve"
    return updater


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # REVE holds a charger that reached a session limit in subState 9, the
        # same code it uses for waiting on an external start.
        ({"energyLimitS": 1, "energyLimit": 1.0, "sessionEnergy": 1.0}, "Energy Limit Reached"),
        ({"energyLimitS": 1, "energyLimit": 1.0, "sessionEnergy": 0.9996}, "Energy Limit Reached"),
        ({"timeLimitS": 1, "timeLimit": 600, "sessionTime": 600}, "Time Limit Reached"),
        # A rounded reading may fall short by the tolerance (1 s here) and still counts.
        ({"timeLimitS": 1, "timeLimit": 600, "sessionTime": 599}, "Time Limit Reached"),
        ({"timeLimitS": 1, "timeLimit": 600, "sessionTime": 598}, "Waiting for Activation"),
        ({"moneyLimitS": 1, "moneyLimit": 50, "sessionMoney": 50.01}, "Cost Limit Reached"),
        # A limit that is off, or not yet reached, is not the cause.
        ({"energyLimitS": 0, "energyLimit": 1.0, "sessionEnergy": 5.0}, "Waiting for Activation"),
        ({"energyLimitS": 1, "energyLimit": 28.0, "sessionEnergy": 27.0}, "Waiting for Activation"),
        ({"sessionEnergy": 5.0}, "Waiting for Activation"),
        # The user's Stop outranks a limit that happens to be reached too.
        ({"energyLimitS": 1, "energyLimit": 1.0, "sessionEnergy": 1.0, "evseEnabled": 1}, "Stopped by User"),
    ],
)
def test_reve_names_the_session_limit_that_held_the_charge(payload, expected):
    assert get_not_charging_reason(_reve(state=5, subState=9, **payload), None) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # Seen 18.10 09:57 and 11:04: plugged in outside the enabled schedule's
        # window, REVE waits in 3/9 — the code it also uses for Stop.
        ({"sh1Enabled": 1}, "Waiting for Schedule"),
        ({"sh1Enabled": 0, "sh2Enabled": 1}, "Waiting for Schedule"),
        ({"sh1Enabled": 1, "evseEnabled": 1}, "Stopped by User"),
        # No schedule on: nothing says what it waits for.
        ({"sh1Enabled": 0, "sh2Enabled": 0}, "Waiting for Activation"),
        ({}, "Waiting for Activation"),
    ],
)
def test_reve_plugged_in_outside_a_schedule_waits_for_it(payload, expected):
    assert get_not_charging_reason(_reve(state=3, subState=9, **payload), None) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        # Live 05.12 07:01: the window closed mid-charge at 64 % and REVE went
        # 4/0 -> 5/9, not 3/9; the schedule stopped it, the car did not finish.
        ({"sh1Enabled": 1}, "Waiting for Schedule"),
        ({"sh1Enabled": 1, "evseEnabled": 1}, "Stopped by User"),
        ({"sh1Enabled": 1, "energyLimitS": 1, "energyLimit": 1.0, "sessionEnergy": 1.0},
         "Energy Limit Reached"),
        ({"sh1Enabled": 0, "sh2Enabled": 0}, "Waiting for Activation"),
    ],
)
def test_reve_schedule_window_closing_mid_charge_waits_for_the_schedule(payload, expected):
    assert get_not_charging_reason(_reve(state=5, subState=9, **payload), None) == expected


@pytest.mark.parametrize(
    ('state', 'expected'), [(3, 'Waiting for Schedule'), (5, 'Waiting for Activation')]
)
def test_reve_main_fallback_requires_measurements_to_infer_a_schedule_in_state_5(state, expected):
    updater = _reve(state=state, subState=9, sh1Enabled=1, evseEnabled=0)
    updater.session_energy_measured = False
    assert get_not_charging_reason(updater, None) == expected


@pytest.mark.parametrize(("third_enabled", "expected"), [
    (True, "Waiting for Schedule"), (False, "Waiting for Activation"),
])
def test_reve_waits_for_a_schedule_beyond_the_first_two(third_enabled, expected):
    """REVE runs up to eight schedules, set in its app; a third one that is on
    is what the car waits for, not an external start."""
    updater = _reve(state=3, subState=9, sh1Enabled=0, sh2Enabled=0)
    slot = {"name": "", "start": 0, "end": 0, "weekdays": [0, 1, 2, 3, 4, 5, 6],
            "value": 16, "currentLimitEnabled": False}
    updater.reve_schedules = lambda: (
        {**slot, "enabled": False}, {**slot, "enabled": False},
        {**slot, "enabled": third_enabled, "start": 1380, "end": 420},
    )

    assert get_not_charging_reason(updater, None) == expected


def test_a_classic_charger_waiting_in_substate_9_is_not_given_a_schedule_reason():
    classic = _modern(state=3, subState=9, sh1Enabled=1)
    assert get_not_charging_reason(classic, None) == "Waiting for Activation"


def test_a_classic_charger_in_substate_9_is_never_given_a_limit_reason():
    classic = _modern(state=5, subState=9, energyLimitS=1, energyLimit=1.0, sessionEnergy=1.0)
    assert get_not_charging_reason(classic, None) == "Waiting for Activation"
