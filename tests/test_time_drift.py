"""Tests for the Time Drift diagnostic sensor replacing System Time."""
from __future__ import annotations

import time
from datetime import timedelta, timezone

import pytest
from homeassistant.util import dt as dt_util

from conftest import snapshot_of
import custom_components.eveus.sensor_definitions as sd
from custom_components.eveus.const import (
    CLOCK_DRIFT_CLEAR_POLLS,
    CLOCK_DRIFT_TRIGGER_POLLS,
    TIME_DRIFT_QUANTUM_SECONDS,
    TIME_DRIFT_TOLERANCE_SECONDS,
)
from custom_components.eveus.snapshot import EveusSnapshot

TZ_HOURS = 3
TZ_SHIFT = TZ_HOURS * 3600


@pytest.fixture(autouse=True)
def _ha_in_kyiv_summer():
    """Pin HA's local clock to UTC+3 (Kyiv summer time) for every test."""
    original = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(timezone(timedelta(hours=TZ_HOURS)))
    yield
    dt_util.set_default_time_zone(original)


def _updater(offset_seconds: int | None = None, **overrides):
    """Updater whose charger clock is `offset_seconds` away from real time."""
    data: dict[str, object] = {"timeZone": str(TZ_HOURS)}
    if offset_seconds is not None:
        data["systemTime"] = str(int(time.time()) + TZ_SHIFT + offset_seconds)
    data.update(overrides)
    return _snapshot_updater(data)


class _SnapshotUpdater:
    """Updater double whose snapshot follows `data`, as the coordinator's does.

    Derived on read so a test can keep mutating the payload in place
    (`updater.data["systemTime"] = "bad"`) and still be describing one poll.
    """

    available = True
    last_update_success = True

    def __init__(self, data) -> None:
        self.data = data

    @property
    def snapshot(self) -> EveusSnapshot:
        return snapshot_of(self)


def _snapshot_updater(data) -> _SnapshotUpdater:
    return _SnapshotUpdater(data)


# --- EveusSnapshot.charger_wall_clock_s (shared view) ---


def get_charger_wall_clock_seconds(data) -> int | None:
    """Read the charger wall clock the way every consumer now reads it."""
    return EveusSnapshot.parse(data, None).charger_wall_clock_s


def test_charger_wall_clock_returns_validated_system_time() -> None:
    now = int(time.time())
    data = {"systemTime": str(now + TZ_SHIFT), "timeZone": str(TZ_HOURS)}
    assert get_charger_wall_clock_seconds(data) == now + TZ_SHIFT


def test_charger_wall_clock_requires_both_fields() -> None:
    now = int(time.time())
    assert get_charger_wall_clock_seconds({"systemTime": str(now)}) is None
    assert get_charger_wall_clock_seconds({"timeZone": "3"}) is None
    assert get_charger_wall_clock_seconds(None) is None


def test_charger_wall_clock_rejects_out_of_range_values() -> None:
    assert get_charger_wall_clock_seconds({"systemTime": "-1", "timeZone": "3"}) is None
    assert (
        get_charger_wall_clock_seconds({"systemTime": "99999999999", "timeZone": "3"})
        is None
    )
    now = str(int(time.time()))
    assert get_charger_wall_clock_seconds({"systemTime": now, "timeZone": "15"}) is None
    assert (
        get_charger_wall_clock_seconds({"systemTime": now, "timeZone": "-13"}) is None
    )


# --- get_time_drift ---


def test_time_drift_is_zero_when_in_sync() -> None:
    assert sd.get_time_drift(_updater(0), None) == 0


def test_time_drift_tolerates_small_jitter() -> None:
    assert sd.get_time_drift(_updater(3), None) == 0
    assert sd.get_time_drift(_updater(-3), None) == 0


def test_time_drift_tolerance_band_is_inclusive_at_both_signs() -> None:
    """A drift of EXACTLY the tolerance still reads in sync.

    `abs(drift) <= TIME_DRIFT_TOLERANCE_SECONDS` is the one comparison in this
    getter whose boundary nothing else pins: the jitter cases sit inside the
    band and the signed-drift cases sit far outside it, so a `<` would have
    changed only this single second either way. It matters because the value
    just past the band does not read 5 s either -- it snaps to the 30 s
    quantum, which rounds anything up to 15 s to zero as well. That is why the
    branch cannot be killed by a mutation test and carries a pragma: the
    tolerance is a fast path to an answer the quantum already gives, for any
    tolerance below half a quantum. It is still the branch that DOCUMENTS
    "in sync", and the first place a future narrower quantum would show up.
    """
    tolerance = TIME_DRIFT_TOLERANCE_SECONDS
    assert tolerance * 2 <= TIME_DRIFT_QUANTUM_SECONDS, (
        "the tolerance has grown past half the quantum: it now has an effect "
        "the quantum does not, and needs its own boundary coverage"
    )

    assert sd.get_time_drift(_updater(tolerance), None) == 0
    assert sd.get_time_drift(_updater(-tolerance), None) == 0
    # The first drift that is genuinely reported rather than absorbed.
    assert sd.get_time_drift(_updater(TIME_DRIFT_QUANTUM_SECONDS), None) != 0


def test_time_drift_reports_signed_drift() -> None:
    assert sd.get_time_drift(_updater(-3600), None) == -3600
    assert sd.get_time_drift(_updater(3600), None) == 3600


def test_time_drift_quantizes_to_suppress_poll_jitter() -> None:
    # Beyond the tolerance band values snap to a 30 s grid so that a handful of
    # seconds of poll-timing noise never produces a new recorded state.
    assert sd.get_time_drift(_updater(123), None) == 120
    assert sd.get_time_drift(_updater(-123), None) == -120


def test_time_drift_unknown_on_missing_or_corrupt_data() -> None:
    assert sd.get_time_drift(_updater(None), None) is None
    assert sd.get_time_drift(_updater(0, systemTime="bad"), None) is None
    assert sd.get_time_drift(_updater(0, timeZone="bad"), None) is None
    assert sd.get_time_drift(_snapshot_updater(None), None) is None


def test_time_drift_handles_data_access_exception_without_raising() -> None:
    class BrokenUpdater:
        available = True

        @property
        def data(self):
            raise RuntimeError("boom")

    assert sd.get_time_drift(BrokenUpdater(), None) is None


def test_time_drift_exception_log_names_the_class_without_text_or_traceback(caplog) -> None:
    """The except-block debug log names the exception class only: its text and
    traceback can carry charger content, so neither reaches the record."""
    import logging

    class BrokenUpdater:
        available = True

        @property
        def snapshot(self):
            raise RuntimeError("TOKEN-SENTINEL")

    # The rate limiter is a module-level singleton shared across tests; clear
    # this key so an earlier test's call doesn't suppress ours.
    sd._SENSOR_FUNCTION_LOG._last_logs.pop("get_time_drift", None)

    with caplog.at_level(
        logging.DEBUG, logger="custom_components.eveus.sensor_definitions"
    ):
        caplog.clear()
        sd.get_time_drift(BrokenUpdater(), None)
        matching = [r for r in caplog.records if "Error getting time drift" in r.message]
        assert matching, "expected a debug log for the caught exception"
        assert matching[0].exc_info is None
        assert "RuntimeError" in matching[0].message
        assert "TOKEN-SENTINEL" not in caplog.text


# --- spec wiring: Time Drift replaces System Time ---


def test_time_drift_spec_replaces_system_time() -> None:
    specs = {spec.key: spec for spec in sd.get_sensor_specifications()}
    assert "system_time" not in specs
    drift = specs["time_drift"]
    assert drift.name == "Time Drift"
    assert drift.native_unit_of_measurement == "s"
    assert drift.value_fn is sd.get_time_drift
    assert not hasattr(sd, "get_system_time")


# --- registry cleanup: the retired System Time entity is pruned on setup ---


class _FakeRegistry:
    def __init__(self) -> None:
        self.removed: list[str] = []

    def async_get_entity_id(self, platform: str, domain: str, unique_id: str) -> str:
        return f"{platform}.{unique_id}"

    def async_remove(self, entity_id: str) -> None:
        self.removed.append(entity_id)


def test_prune_always_removes_retired_entities(monkeypatch) -> None:
    from custom_components import eveus

    reg = _FakeRegistry()
    monkeypatch.setattr(eveus.er, "async_get", lambda hass: reg)
    eveus._prune_unused_entities(object(), 1, eveus.SOC_MODE_ADVANCED, 3)
    assert reg.removed == [
        "sensor.eveus_system_time",
        "switch.eveus_adaptive_mode",
        "number.eveus_minimum_voltage",
        "sensor.eveus_adaptive_voltage_threshold",
    ]


def test_prune_removes_retired_entity_with_device_suffix(monkeypatch) -> None:
    from custom_components import eveus

    reg = _FakeRegistry()
    monkeypatch.setattr(eveus.er, "async_get", lambda hass: reg)
    eveus._prune_unused_entities(object(), 2, eveus.SOC_MODE_ADVANCED, 3)
    assert reg.removed == [
        "sensor.eveus2_system_time",
        "switch.eveus2_adaptive_mode",
        "number.eveus2_minimum_voltage",
        "sensor.eveus2_adaptive_voltage_threshold",
    ]


# --- hysteresis: boundary jitter must not alternate the reported state ---


def _set_offset(updater, offset_seconds: int) -> None:
    updater.data["systemTime"] = str(int(time.time()) + TZ_SHIFT + offset_seconds)


def test_time_drift_boundary_jitter_does_not_flap(monkeypatch) -> None:
    updater = _updater(5)
    assert sd.get_time_drift(updater, None) == 0
    # raw drift oscillating 5 <-> 6 across the tolerance boundary stays 0
    for offset in (6, 5, 6):
        _set_offset(updater, offset)
        assert sd.get_time_drift(updater, None) == 0


def test_time_drift_quantization_boundary_does_not_flap() -> None:
    updater = _updater(44)
    first = sd.get_time_drift(updater, None)
    for offset in (45, 44, 45):
        _set_offset(updater, offset)
        assert sd.get_time_drift(updater, None) == first


def test_time_drift_hysteresis_boundary_is_inclusive() -> None:
    """Hysteresis keeps the last report when the raw drift is within exactly
    TIME_DRIFT_QUANTUM_SECONDS (30 s) of it, not just strictly less -- the
    boundary check is `<=`, so a jump of exactly 30 s from the last report
    must still be suppressed."""
    updater = _updater(60)
    assert sd.get_time_drift(updater, None) == 60
    # New raw drift is exactly 30 s away from the last report (60); the
    # quantized candidate for drift=90 would be 90, but hysteresis must
    # clamp it back to the last report (60).
    _set_offset(updater, 90)
    assert sd.get_time_drift(updater, None) == 60


def test_time_drift_still_tracks_real_drift_changes() -> None:
    updater = _updater(0)
    assert sd.get_time_drift(updater, None) == 0
    _set_offset(updater, 60)
    assert sd.get_time_drift(updater, None) == 60
    _set_offset(updater, -120)
    assert sd.get_time_drift(updater, None) == -120


def test_time_drift_hysteresis_survives_a_corrupt_poll() -> None:
    updater = _updater(60)
    assert sd.get_time_drift(updater, None) == 60
    updater.data["systemTime"] = "bad"
    assert sd.get_time_drift(updater, None) is None
    _set_offset(updater, 62)
    assert sd.get_time_drift(updater, None) == 60


# --- wall-clock awareness: wrong Time Zone select / DST mismatch is visible ---


def test_time_drift_detects_wrong_timezone_select() -> None:
    # Charger clock synced (UTC correct) but its Time Zone select says +2
    # while HA runs +3: the charger's wall clock is an hour behind, schedules
    # would mistime, and the sensor must say so.
    now = int(time.time())
    updater = _snapshot_updater({"systemTime": str(now + 2 * 3600), "timeZone": "2"})
    assert sd.get_time_drift(updater, None) == -3600


def test_time_drift_detects_dst_mismatch() -> None:
    # After a DST change HA moves to +2 (winter) while the charger's fixed
    # offset stays +3: charger wall clock is now an hour ahead.
    dt_util.set_default_time_zone(timezone(timedelta(hours=2)))
    assert sd.get_time_drift(_updater(0), None) == 3600


# --- repair classification: wrong timezone vs clock needs syncing ---


def _drift_payload(drift_seconds: int) -> dict:
    """A charger whose offset is wrong by the drift's whole hours (its UTC
    clock is right but for the rest): what a wrong Time Zone looks like."""
    return {
        "systemTime": int(time.time()) + TZ_SHIFT + drift_seconds,
        "timeZone": str(TZ_HOURS + round(drift_seconds / 3600)),
    }


def _fired_tracker(drift_seconds: int):
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker()
    decision = None
    for _ in range(3):
        decision = tracker.evaluate(
            EveusSnapshot.parse(_drift_payload(drift_seconds), None)
        )
    assert decision is True
    return tracker


def test_tracker_missing_time_fields_reset_rekey_state() -> None:
    # A successful poll that omits the time fields can't classify drift; it must
    # not advance the re-key streak on stale state or leave `still_drifted` set,
    # or two such polls could re-publish a stale clock-drift message.
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker()
    tracker.still_drifted = True
    tracker.rekey_streak = 2

    assert tracker.evaluate(EveusSnapshot.empty()) is None
    assert tracker.still_drifted is False
    assert tracker.rekey_streak == 0


def test_tracker_classifies_whole_hour_drift_as_timezone() -> None:
    assert _fired_tracker(-3600).kind == "timezone"
    assert _fired_tracker(3600).kind == "timezone"
    # RTC slightly off on top of a wrong-by-two-hours timezone still counts
    assert _fired_tracker(-7180).kind == "timezone"


def test_tracker_classifies_other_drift_as_sync() -> None:
    assert _fired_tracker(900).kind == "sync"
    assert _fired_tracker(-1800).kind == "sync"


@pytest.mark.parametrize("drift", [3600, -7200])
def test_whole_hours_on_a_charger_already_at_ha_offset_are_a_clock_to_sync(drift) -> None:
    """The wall clock is UTC plus the offset: with the offset already right,
    the hours are in the charger's UTC clock, which only Sync Time fixes."""
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker()
    payload = {"systemTime": int(time.time()) + TZ_SHIFT + drift, "timeZone": str(TZ_HOURS)}
    for _ in range(3):
        tracker.evaluate(EveusSnapshot.parse(payload, None))

    assert (tracker.kind, tracker.hours) == ("sync", 0)


def test_tracker_reports_hours_for_timezone_kind() -> None:
    assert _fired_tracker(-3600).hours == 1
    assert _fired_tracker(7220).hours == 2


def test_clock_drift_issue_uses_kind_specific_translation_key(monkeypatch) -> None:
    from types import SimpleNamespace as NS

    from custom_components import eveus

    created: list[dict] = []
    monkeypatch.setattr(
        eveus.ir,
        "async_create_issue",
        lambda hass, domain, issue_id, **kw: created.append(kw),
    )
    entry = NS(entry_id="e1", data={})

    for drift, key in ((-3600, "clock_drift_timezone"), (900, "clock_drift")):
        tracker = eveus.ClockDriftTracker()
        updater = _snapshot_updater(None)
        for _ in range(3):
            updater.data = _drift_payload(drift)
            eveus.update_clock_drift_issue(object(), entry, updater, tracker)
        assert created[-1]["translation_key"] == key
    assert created[0]["translation_placeholders"] == {"hours": "1"}


def test_timezone_repair_text_exists_in_all_locales() -> None:
    import json
    from pathlib import Path

    base = Path("custom_components/eveus")
    for name in ("strings.json", "translations/en.json", "translations/uk.json"):
        issues = json.loads((base / name).read_text())["issues"]
        desc = issues["clock_drift_timezone"]["description"]
        assert "Time Zone" in desc or "Часовий пояс" in desc, name
        assert "{hours}" in desc, name


def test_charger_wall_clock_is_a_snapshot_view() -> None:
    """The charger's wall clock and its RTC/timezone sanity windows belong to
    the shared parse, so the Time Drift sensor and the clock-drift notice can
    never read it two different ways."""
    from custom_components.eveus.snapshot import EveusSnapshot

    now = int(time.time())
    assert (
        EveusSnapshot.parse(
            {"systemTime": now + TZ_SHIFT, "timeZone": 3}, None
        ).charger_wall_clock_s
        == now + TZ_SHIFT
    )
    for bad in (
        {"systemTime": 0, "timeZone": 3},
        {"systemTime": -1, "timeZone": 3},
        {"systemTime": 99999999999, "timeZone": 3},
        {"systemTime": now, "timeZone": 15},
        {"systemTime": now, "timeZone": -13},
        {"systemTime": now},
        {"timeZone": 3},
    ):
        assert EveusSnapshot.parse(bad, None).charger_wall_clock_s is None


# --- a notice already in the registry at setup ---


def _issue(active: bool, message: str = "clock_drift", placeholders=None):
    from types import SimpleNamespace

    return SimpleNamespace(
        active=active, translation_key=message, translation_placeholders=placeholders
    )


def _poll(tracker, drift_seconds: int, times: int = 1):
    decisions = [
        tracker.evaluate(EveusSnapshot.parse(_drift_payload(drift_seconds), None))
        for _ in range(times)
    ]
    return decisions[-1]


@pytest.mark.parametrize(
    ("message", "placeholders", "published"),
    [
        ("clock_drift", None, ("sync", 0)),
        ("clock_drift_timezone", {"hours": "2"}, ("timezone", 2)),
        ("clock_drift_timezone_following", {"hours": "1"}, ("timezone_following", 1)),
        ("clock_drift_fractional_timezone", None, ("fractional", 0)),
        ("clock_drift_timezone", {"hours": "x"}, ("timezone", 0)),
    ],
)
def test_a_notice_kept_across_a_reload_resumes_raised_with_its_message(
    message, placeholders, published
) -> None:
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker.resuming(_issue(True, message, placeholders))
    assert tracker.published == published
    assert _poll(tracker, -3600, 5) is None  # already raised: not raised again


def test_a_restored_notice_is_raised_again_by_a_drift() -> None:
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker.resuming(_issue(False))
    assert tracker.published is None
    assert _poll(tracker, -3600, CLOCK_DRIFT_TRIGGER_POLLS - 1) is None
    assert _poll(tracker, -3600) is True
    # Raised again: from now on it clears like any other.
    assert _poll(tracker, 0, CLOCK_DRIFT_CLEAR_POLLS - 1) is None
    assert _poll(tracker, 0) is False


def test_a_restored_notice_is_cleared_by_a_recovery() -> None:
    """Otherwise its Ignore would hide the next, unrelated drift."""
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker.resuming(_issue(False))
    assert _poll(tracker, 0, CLOCK_DRIFT_CLEAR_POLLS - 1) is None
    assert _poll(tracker, 0) is False
    assert _poll(tracker, 0, 3) is None


def test_a_drift_inside_the_dead_band_does_not_clear_a_restored_notice() -> None:
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker.resuming(_issue(False))
    assert _poll(tracker, 300, 5) is None
    assert _poll(tracker, 0, CLOCK_DRIFT_CLEAR_POLLS - 1) is None
    assert _poll(tracker, 0) is False


def test_without_a_notice_in_the_registry_the_tracker_starts_fresh() -> None:
    from custom_components.eveus import ClockDriftTracker

    tracker = ClockDriftTracker.resuming(None)
    assert tracker.published is None
    assert _poll(tracker, 0, 5) is None
