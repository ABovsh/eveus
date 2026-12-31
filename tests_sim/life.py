"""One life: a list of plain steps, and the rules that must hold at every moment.

A life is JSON, so it can be stored, shortened, run against an old release or
compared between two versions. A step that makes no sense at its moment (pull a
plug that is not in) is skipped, so any part of a life is a life again.
"""

from __future__ import annotations

import asyncio
import copy
import json
import random
import signal
from collections import Counter
from datetime import datetime
from itertools import pairwise
from typing import Any

from .chargers import BLINK, CHARGING, COMPLETE, CONNECTED, ERROR, FAMILIES, PAUSED, STANDBY, Charger, in_window
from .world import CAR_SENSOR, HOST, Clock, World, run_world

# A charger that has been well for this long must be shown exactly as it is.
SETTLE = 330.0
# REVE's schedules and tariffs are read every five minutes, not on every poll.
SLOW_SETTLE = 700.0
# Home Assistant writes its restore data every 15 minutes; a crash loses the rest.
SAVED = 960.0
# What a person sets here is on disk a moment later, so a crash does not lose it.
WRITTEN = 5.0
# The shortest time between its stop and its next start.
RESTART = 15.0
# Seconds of processor time that a few virtual ones may take.
STUCK = 40.0
CHUNK = 20.0
STATE_NAMES = {
    STANDBY: ("Standby",), CONNECTED: ("Connected",), CHARGING: ("Charging",),
    COMPLETE: ("Charge Complete",), PAUSED: ("Paused",), ERROR: ("Error",),
}
REASONS = {
    1: "Stopped by User", 2: "Energy Limit Reached", 3: "Time Limit Reached",
    5: "Waiting for Schedule",
}
ADAPTIVE = {0: "Off", 1: "Voltage", 2: "Auto", 3: "Power", 4: "Auto 2"}
# Kept by Home Assistant itself, so an unreachable charger does not hide them.
ALWAYS_SHOWN = (
    "connection_quality", "last_session", "initial_soc", "target_soc", "battery_capacity",
    "soc_correction", "follow_ha_time_zone", "limit_soc_enabled", "force_refresh",
    "last_charging",
)
OUTAGE_LOGS = ("Error fetching", "did not answer during setup", "Timeout fetching")

# A session clock below this (s) tells no swap or restart between two polls:
# the clock is trusted to 30 s and 0.2 % of the time passed.
SWAP_UNSEEN = 31

# The controls that can stop a charge.
STOPS = {"stop_charging", "one_charge", "limit_soc_enabled"}
# Kept in Home Assistant: a charger that does nothing cannot ignore these.
AT_HOME = {"target_soc", "initial_soc", "limit_soc_enabled"}


def is_stop(key: str, value: Any) -> bool:
    """Whether a write to the charger tells it to stop, on any firmware."""
    return (key, value) in (("evseEnabled", 1), ("chargingCommand", 2)) or (
        key == "limitsStatus" and bool(int(value) & 512)
    )


def number(text: Any) -> float | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def near(text: Any, truth: float, tolerance: float) -> bool:
    value = number(text)
    return value is not None and abs(value - truth) <= tolerance


class Meter:
    """The long-term statistic the Home Assistant recorder keeps for one entity."""

    def __init__(self, value: float, reset: Any, resets_by_marker: bool) -> None:
        self.last, self.reset, self.by_marker, self.sum = value, reset, resets_by_marker, 0.0

    def add(self, value: float, reset: Any) -> None:
        if self.by_marker:
            new_cycle = reset is not None and reset != self.reset
        else:
            new_cycle = value < 0.9 * self.last
        self.sum += value if new_cycle else value - self.last
        self.last, self.reset = value, reset


class Life:
    """Runs the steps of one life and collects every broken rule."""

    def __init__(self, world: World, plan: dict[str, Any]) -> None:
        self.world, self.plan = world, plan
        self.charger: Charger = world.charger
        self.clock: Clock = world.clock
        self.failures: list[dict[str, Any]] = []
        self.trace: list[list[Any]] = []
        self.at = -1
        self.snapshots: list[dict[str, Any]] = []
        # What the person asked for.
        self.target, self.limit_on = 80.0, False
        self.wanted: dict[str, Any] = {}
        # What the SOC limit has done during this plug-in.
        self.stopped_at: float | None = None
        self.resumed = False
        self.over_since: float | None = None
        self.shown_controls: dict[str, str] = {}
        self.asked_at: dict[str, float] = {}
        self.soc_known = False
        # When something last kept Home Assistant from seeing the charger.
        self.trouble = self.clock.monotonic()
        self.dark_since: float | None = None
        self.dark_checked = False
        self.last_store_change = self.clock.monotonic()
        self.seen_writes = self.seen_changes = self.seen_events = 0
        # A number just set here: its value, when, and whether it was shown.
        self.just_set: dict[str, tuple[float, float, bool]] = {}
        self.sessions_shown: set[str] = set()
        self.stop_touched = 0.0
        # Whether the person's last word was that One Charge is on.
        self.one_on = False
        self.missing: set[str] | None = None
        # Whether Home Assistant was watching when the last charge ended.
        self.finish_at, self.finish_seen, self.seen_transitions = 0.0, False, 0
        self.event_mark: tuple[float, int, int, int] | None = None
        self.meters: dict[str, Meter] = {}
        # Truth for the statistics, and the money spent after the last look at a session.
        self.meter_start: dict[str, float] | None = None
        self.seen_cost = self.unseen_cost = 0.0

    # -- notes

    def say(self, *what: Any) -> None:
        self.trace.append([self.clock.minutes, *what])

    def fail(self, kind: str, *detail: Any) -> None:
        self.failures.append({
            "kind": kind, "minute": self.clock.minutes, "step": self.at, "detail": list(detail),
        })
        self.say("FAIL", kind, *detail)

    # -- the world as it is

    @property
    def visible(self) -> bool:
        return self.readable and not self.charger.zero_meters

    @property
    def readable(self) -> bool:
        """A charger that boots with zero meters already tells of its session."""
        charger = self.charger
        return (
            self.world.loaded and charger.power and charger.net and charger.damage is None
            and getattr(charger, "graphql", True) and charger.latency < 2
            and not charger.lost_replies
            and not charger.ignored_writes and not charger.init_silent
        )

    def settled(self, seconds: float = SETTLE) -> bool:
        return self.visible and self.clock.monotonic() - self.trouble >= seconds

    # -- time

    async def run(self, seconds: float) -> None:
        end = self.clock.monotonic() + seconds
        while self.clock.monotonic() < end - 1e-6:
            # Seconds that take no time here; an endless loop would never end.
            signal.setitimer(signal.ITIMER_PROF, STUCK)
            await self.world.sleep(min(CHUNK, end - self.clock.monotonic()))
            self.car_moves()
            self.observe()

    def car_moves(self) -> None:
        if self.plan["car"] == "live" and self.world.car_reading is not None:
            self.world.car_reading = round(self.charger.soc, 1)
        self.world.publish_car()

    def observe(self) -> None:
        now = self.clock.monotonic()
        if not self.visible:
            self.lit_until = min(self.lit_until, self.dark_from)
        elif self.settled(40):
            self.lit_until = float("inf")
        if self.visible:
            if (
                self.world.car_reading is None and self.charger.seconds > 900
                and self.dark_from <= self.power_cut_at
                and now - self.charger.seconds - self.dark_from > 180
            ):
                # Minutes without power, then no network: a car that drove away
                # and came back leaves the same meters and the same clock.
                self.soc_known = False
            self.dark_from = now
            self.watch_old_reading()
        else:
            self.trouble = now
            self.note_blind_swap()
            if not (self.charger.net and self.charger.power):
                self.numbers_of = float("-inf")
        self.watch_finish(now)
        self.watch_writes(by_person=False)
        self.watch_overcharge()
        self.watch_statistics()
        self.watch_darkness(now)
        self.watch_events()

    # -- rules that hold at every moment

    def watch_writes(self, *, by_person: bool, commands: list | tuple = ()) -> None:
        """Only the SOC limit may act without a person, and only for a reason."""
        writes = self.charger.writes[self.seen_writes:]
        self.seen_writes = len(self.charger.writes)
        if by_person:
            if STOPS.intersection(name for name, _value in commands):
                return
            # The limit may have stopped the charge while they were on their way.
            writes = [write for write in writes if is_stop(*write[1:])]
        for _when, key, value in writes:
            if is_stop(key, value):
                self.watch_limit_stop()
            else:
                self.fail("uninvited command", key, value)

    def watch_limit_stop(self) -> None:
        soc = round(self.charger.soc, 2)
        self.watch_swapped_car()
        self.say("the SOC limit stopped the charge at", soc)
        if not self.limit_on:
            self.fail("stopped with the SOC limit off", soc)
        elif self.soc_known and soc < self.target - 1.2:
            self.fail("stopped before the target", soc, self.target)
        elif self.stopped_at is not None and self.resumed and self.target <= self.stopped_at:
            self.fail("stopped again after a resume", soc, self.target)
        self.stopped_at, self.resumed = self.target, False
        self.stop_seconds = self.charger.seconds
        self.stop_to_announce = self.stop_touched = self.limit_stop_at = self.clock.monotonic()
        if self.limit_stop_at - self.power_cut_at < 90:
            # The charger restarts before a poll shows that the Stop worked.
            self.stop_to_announce = 0.0
        self.wanted.pop("stop_charging", None)
        self.wanted.pop("one_charge", None)

    def watch_finish(self, now: float) -> None:
        for when, old, _new in self.charger.transitions[self.seen_transitions:]:
            if old == CHARGING:
                self.finish_at = when
                self.finish_seen = self.visible and when - self.trouble >= 90
                if self.charger.blinked or self.charger.sessions and self.charger.sessions[-1]["blinked"]:
                    # This one was too short to see, so the end before it counts.
                    self.finish_seen = self.finish_seen and self.numbers_of == self.plugged_at
        self.seen_transitions = len(self.charger.transitions)
        if not self.visible and now - self.finish_at < 90:
            self.finish_seen = False

    @property
    def all_limits_off(self) -> bool:
        """REVE has no such switch, though its status page has the field, set."""
        return self.charger.family != "reve" and bool(self.charger.main.get("suspendLimits"))

    def watch_overcharge(self) -> None:
        charger = self.charger
        late = (
            self.limit_on and self.soc_known and self.settled(240) and charger.charging
            and charger.soc > self.target + 2
            and not (self.resumed or self.all_limits_off)
        )
        now = self.clock.monotonic()
        if not late:
            self.over_since = None
        elif self.over_since is None:
            self.over_since = now
        elif now - self.over_since > 120:
            self.over_since = float("inf")
            self.fail("charged past the target", round(charger.soc, 2), self.target)

    def watch_statistics(self) -> None:
        changes = self.world.changes[self.seen_changes:]
        self.seen_changes = len(self.world.changes)
        for _when, entity_id, state in changes:
            if entity_id.endswith(tuple(self.plan.get("follow", ()))):
                self.say("shows", entity_id.split("_charger_", 1)[-1], state and state.state)
            if entity_id.endswith("_soc_percent"):
                self.watch_battery(state and number(state.state))
            if state:
                self.watch_flash(entity_id.split("_charger_", 1)[-1], state.state)
            kind = state and state.attributes.get("state_class")
            value = state and number(state.state)
            if kind not in ("total", "total_increasing") or value is None:
                continue
            name = entity_id.split("_charger_", 1)[1]
            reset = state.attributes.get("last_reset")
            if name in self.meters:
                self.meters[name].add(value, reset)
            else:
                self.meters[name] = Meter(value, reset, kind == "total")
        if self.settled(90):
            self.watch_swapped_car()
            if self.charger.plugged:
                self.seen_cost = self.charger.cost
                if not self.charger.fault:
                    # The session clock is not compared while a fault hides the plug.
                    self.seen_seconds = self.charger.seconds

    def watch_flash(self, name: str, shown: str) -> None:
        """What is wrong for a moment can still start an automation."""
        charger = self.charger
        if name in self.just_set:
            value, when, seen = self.just_set[name]
            if near(shown, value, 0.06):
                self.just_set[name] = (value, when, True)
            elif seen and number(shown) is not None and self.clock.monotonic() - when < 90 and self.same(
                charger.controls().get(name), value
            ):
                self.fail(f"{name} jumped back", shown, value)
        truth = charger.controls().get(name)
        if isinstance(truth, bool):
            truth = "on" if truth else "off"
        if truth is not None and shown not in ("unavailable", "unknown"):
            # With nothing read, a control has no reason to change its mind.
            asked_at = self.asked_at.get(name, -999)
            if name in ("stop_charging", "manual_mode"):
                # The SOC limit asks for a Stop as a person does.
                asked_at = max(asked_at, self.limit_stop_at)
            if not charger.net and self.clock.monotonic() - asked_at > 120 and (
                not self.same(truth, shown) and self.same(truth, self.shown_controls.get(name))
            ):
                self.fail(f"{name} went back to an old value", shown, truth)
            self.shown_controls[name] = shown
        if name == "stop_charging" and shown == "on" and charger.charging and getattr(charger, "graphql", True) and (
            self.clock.monotonic() - self.stop_touched > 300
        ) and not (
            # The SOC limit had stopped the last car, which was swapped unseen a moment later.
            0 < self.limit_stop_at <= self.unplugged_at and self.clock.monotonic() - self.trouble < 120
        ):
            self.fail("Stop Charging flashed on")
        if name == "limit_energy" and number(shown) and self.typed_limit:
            self.limit_shown = True
        # A limit set while the control itself is still coming up shows next.
        if name == "limit_energy" and number(shown) == 0 and self.typed_limit and self.limit_shown:
            self.fail("a kept limit showed 0", self.typed_limit)
        if name == "last_session_energy" and number(shown) == 0 and (
            # At a start the one before is shown first.
            self.started_at + 60 < self.finish_at > self.clock.monotonic() - 300
        ):
            ended = charger.energy if charger.plugged else charger.sessions[-1]["energy"]
            if ended > 0.1:
                self.fail("an empty last session", round(ended, 2))
        if name.startswith("last_session_") and shown not in ("unavailable", "unknown"):
            self.sessions_shown.add(name)
        if name == "session_energy" and number(shown) and charger.charging:
            self.numbers_of = self.plugged_at
        # A REVE charge that ran wholly behind a silent interface has no numbers.
        known = self.numbers_of == self.plugged_at and not name.endswith(("voltage", "temperature"))
        if name in self.sessions_shown and shown == "unknown":
            self.sessions_shown.discard(name)
            if known:
                self.fail("the last session was forgotten", name)

    def watch_events(self) -> None:
        """No charge or stop may be announced that the charger knows nothing of."""
        events = self.world.events[self.seen_events:]
        self.seen_events = len(self.world.events)
        for when, name, _data in events:
            if name == "soc_limit_reached" and self.charger.charging and (
                self.clock.monotonic() - max(self.limit_stop_at, self.stop_touched) > 60
            ):
                self.fail("announced a SOC stop that never was")
            if name == "charging_started" and not self.charger.charging and not any(
                CHARGING in change[1:] and when - change[0] < 600 for change in self.charger.transitions
            ):
                self.fail("announced a charge that never was")
            if name == "car_disconnected" and self.charger.plugged and not any(
                STANDBY in change[1:] and when - change[0] < 600 for change in self.charger.transitions
            ) and when - self.trouble > 300:
                self.fail("announced a car leaving that never left")

    def watch_battery(self, shown: float | None) -> None:
        """A battery being charged does not lose what it had."""
        typed = self.asked_at.get("initial_soc", float("-inf"))
        if typed - self.trouble > 90:
            typed = float("-inf")
        # A level typed before a poll shows the new session is added to the old one.
        lately = self.clock.monotonic() - max(self.plugged_at, self.started_at, typed) < 240
        # A session that begins as the integration reloads is settled as it starts.
        lately = lately or self.clock.monotonic() - self.reloaded_at < 60 > self.charger.seconds
        if shown is None or lately or not (self.soc_known and self.charger.plugged):
            return
        # Falling to the true level is a correction, as after a car swapped in a second.
        if shown < min(self.shown_soc, self.charger.soc) - 1.5:
            self.fail("the battery level fell", shown, self.shown_soc)
        # Only what was right can be lost; the last car's level may still show.
        self.shown_soc = shown if near(shown, self.charger.soc, 3) else 0.0

    were_off = crashed = mode_unknown = started_dark = False
    cut_at = power_cut_at = float("-inf")
    short_sessions = 0
    reloaded_at = net_lost_at = float("-inf")
    cut_seconds = shown_soc = started_at = stop_to_announce = stop_seconds = down_at = 0.0

    def session_ends(self) -> None:
        seen_cost, self.seen_cost = self.seen_cost, 0.0
        self.unseen_cost += max(0.0, self.charger.cost - seen_cost)
        # Of several cars in one gap the one that stayed least hides the next best.
        seconds = min(self.seen_seconds, self.charger.seconds)
        if self.crashed and self.world.hass is None:
            # The clock Home Assistant remembers is that of its last save.
            seconds = max(0.0, seconds - SAVED)
        gap_from = self.trouble if self.readable else self.dark_from
        if (self.charger.fault or not self.settled(90)) and self.last_seen is None:
            # A fault hides the plug: what comes and goes meanwhile is not seen.
            self.last_seen = (gap_from, seconds, seen_cost)
        elif self.last_seen is not None:
            # A charger that answered in between began a new gap.
            since = gap_from if self.readable else self.last_seen[0]
            self.last_seen = (since, min(self.last_seen[1], seconds), self.last_seen[2])

    def note_blind_swap(self) -> None:
        """A swap just before Home Assistant went blind is as hidden as one during it."""
        if self.unseen_start is None and self.charger.sessions and self.clock.monotonic() - self.plugged_at < 40:
            self.unseen_start = self.charger.sessions[-1]
        if self.last_seen is None and self.quick_swap and self.clock.monotonic() - self.plugged_at < 40:
            self.last_seen = (self.unplugged_at, self.left_after, self.charger.sessions[-1]["cost"])
        left = not self.charger.plugged and self.clock.monotonic() - self.unplugged_at < 40
        if self.last_seen is None and left and self.charger.sessions:
            # Nor was it seen to leave; another may come before the next question.
            self.last_seen = (self.unplugged_at, self.left_after, self.charger.sessions[-1]["cost"])

    def meters_tell(self, energy: float) -> bool:
        """Counter A tells a session nobody saw end from the running one, unless
        it was reset meanwhile."""
        reset = self.clock.monotonic() - self.last_reset < self.charger.seconds + 7200
        return energy > 0.15 and not reset

    def watch_swapped_car(self) -> None:
        """Accept the one swap Home Assistant cannot notice.

        A car swapped while Home Assistant was blind shows only as a session
        clock or meter that went back. When both already passed the old values,
        REVE's clock still tells (it is known to run on through a pause, and is
        compared after five blind minutes); on Eveus firmware nobody has recorded
        whether it does, so the integration keeps the old car there.
        """
        if self.unseen_start:
            # Session Cost documents this: a charge that began unseen counts in
            # full only when the session clock shows it.
            if self.charger.seconds + 90 >= self.unseen_start["seconds"] and not self.meters_tell(
                self.unseen_start["energy"]
            ):
                self.unseen_cost += self.unseen_start["cost"]
            self.unseen_start = None
        if self.last_seen is None or self.charger.fault:
            return
        (since, seconds, cost), self.last_seen = self.last_seen, None
        charger = self.charger
        blind = self.clock.monotonic() - since
        # The clock is trusted to 2 minutes and 5 %; a swap within that stays hidden.
        behind = seconds + blind - charger.seconds
        long_gap = blind > 600 and behind > 150 + 0.05 * blind
        if charger.family == "reve" and blind > 600 and not long_gap and charger.seconds >= seconds:
            # Manual mode and the session record go by the clock alone.
            self.mode_unknown = self.record_hidden = True
        if charger.plugged and charger.seconds + 90 >= seconds and not (
            charger.family == "reve" and long_gap
            or charger.sessions and self.meters_tell(charger.sessions[-1]["energy"])
        ):
            self.soc_known = False
            self.unseen_cost += cost

    def watch_old_reading(self) -> None:
        """A car that rarely reports, plugged in unseen: nobody can tell whether
        its reading is from before the charge or from now."""
        if self.charger.family == "legacy" and self.charger.stop:
            # A Stop hides the car on 1.x, so after it the car may be another one.
            self.hidden_by_stop = True
            return
        # An ordinary plug-in waits for its first poll too, and hides nothing.
        hidden = not self.seen_plug and (self.hidden_by_stop or self.trouble > self.plugged_at)
        self.hidden_by_stop = False
        # Home Assistant sees the plug-in with its first question after it.
        # Before 1.x is known by its firmware page, its state tells no plug-in.
        self.seen_plug = self.seen_plug or bool(self.charger.requests) and (
            self.charger.requests[-1][0] > self.plugged_at
            and self.clock.monotonic() >= self.trouble
        )
        if self.plan["car"] == "rare" and hidden and self.charger.soc > self.start_soc + 0.5:
            self.soc_known = False

    same_level = False
    levels: list[float] = []
    fault_hides_car = typed_in_fault = record_hidden = False
    seen_plug = hidden_by_stop = faulted = car_waited = quick_swap = False
    swap_before_fault: float | None = None
    settings_off_until = float("-inf")
    lit_until = float("inf")
    dark_from = seen_seconds = plugged_at = unplugged_at = 0.0
    last_seen: tuple[float, float, float] | None = None
    unseen_start: dict[str, float] | None = None

    def watch_darkness(self, now: float) -> None:
        """Old readings must not pose as current ones while the charger is silent."""
        charger = self.charger
        dark = self.world.loaded and not (charger.power and charger.net)
        if not dark:
            self.dark_since, self.dark_checked, self.started_dark = None, False, False
            return
        self.dark_since = self.dark_since or now
        if self.started_dark and 280 <= now - self.dark_since < 300:
            # Silent since the start, there is no reading a quick retry could save.
            polls = self.polls_since(now - 240)
            if polls > 4:
                self.fail("a silent charger asked too often", polls)
        if now - self.dark_since < 900 or self.dark_checked:
            return
        self.dark_checked = True
        shown = [
            name for name, state in self.world.entities().items()
            if state.state != "unavailable" and not name.startswith(ALWAYS_SHOWN)
        ]
        if shown:
            self.fail("shown while the charger is silent", sorted(shown))
        polls = self.polls_since(now - 480)
        if polls > 10:
            self.fail("a silent charger asked too often", polls)

    def polls_since(self, start: float) -> int:
        asked = [when for when, _path in self.charger.requests if when > start]
        # REVE is asked at two addresses, one after the other.
        return sum(later - earlier > 20 for earlier, later in pairwise([0.0, *asked]))

    # -- the steps

    async def do_wait(self, seconds: float) -> None:
        await self.run(seconds)

    async def do_plug(self, soc: float) -> None:
        if self.charger.plugged:
            return
        if not self.settled(90) and self.charger.sessions:
            self.unseen_start = self.charger.sessions[-1]
        hidden = not self.settled(90) or self.charger.family == "legacy" and self.charger.stop
        same_level = float(soc) in (self.world.car_reading, *self.levels) and self.plan["car"] == "rare"
        self.levels = [*self.levels[-2:], float(soc)]
        self.charger.plug(soc)
        self.start_soc = soc
        self.new_plug_in()
        self.seen_plug = self.faulted = self.car_waited = self.record_hidden = False
        self.short_sessions = 0
        self.plugged_at = self.clock.monotonic()
        # Out and in again between two polls: nobody saw the charge end.
        self.quick_swap = self.plugged_at - self.unplugged_at < 40
        if self.world.car_reading is not None:
            self.world.car_reading = float(soc)
        self.soc_known = self.world.car_reading is not None
        if self.charger.fault and self.fault_hides_car and self.typed_in_fault:
            # Typed for the car that left or for this one: the fault hides both.
            self.soc_known = False
        if self.quick_swap and self.left_after < SWAP_UNSEEN:
            # The first one was gone before its session had a clock to compare.
            self.soc_known, self.mode_unknown = False, True
        if self.quick_swap and (self.left_after < 94 or self.settled(90)) and not getattr(
            self.charger, "has_manual_control", True
        ):
            # Older REVE does not tell its mode, and nobody saw the car leave.
            self.mode_unknown = True
        if self.quick_swap and self.plan["car"] == "rare" and self.charger.requests and (
            self.plugged_at - self.charger.requests[-1][0] < 5
        ):
            # One sensor speaks for one car: here it is another's in the same poll.
            self.soc_known = False
        self.same_level = same_level
        if same_level and (hidden or self.quick_swap):
            # Out of sight or between two polls, a car with the reading of the one
            # before is the same car, asleep since before a power cut.
            self.soc_known = False
        self.world.publish_car()
        self.say("plug", soc)

    async def do_unplug(self) -> None:
        if not self.charger.plugged:
            return
        self.charger.tick()
        # The SOC limit may have acted in this very second.
        self.watch_writes(by_person=False)
        self.session_ends()
        self.say("unplug", round(self.charger.energy, 2))
        self.left_after = self.charger.seconds
        self.charger.unplug()
        self.unplugged_at = self.clock.monotonic()
        if min(self.unplugged_at, self.lit_until) - self.stop_to_announce < 90:
            # The car left before a poll could show that the Stop worked.
            self.stop_to_announce = 0.0
        self.one_on = False
        if self.unseen_limit is not None and not self.settled(90):
            self.typed_limit = self.unseen_limit
        self.unseen_limit = None
        self.new_plug_in()
        self.soc_known = False

    def new_plug_in(self) -> None:
        self.mode_unknown = False
        self.swap_before_fault = None
        self.shown_soc, self.typed_soc, self.typed_early = 0.0, None, False
        self.stop_touched = self.clock.monotonic()
        self.stopped_at, self.resumed = None, False
        # What the charger itself forgets with the car.
        self.wanted.pop("one_charge", None)
        if self.charger.family == "reve":
            for name in list(self.wanted):
                if name.startswith(("limit_", "stop_charging")):
                    self.wanted.pop(name)

    async def do_car_ready(self, ready: bool) -> None:
        self.car_waited = True
        self.charger.app_command("car_ready", ready)

    async def do_car_details(self) -> None:
        """The car's sensor changes only its attributes, not the level."""
        self.world.publish_car(range=round(self.clock.monotonic()))

    async def do_clock(self, seconds: float) -> None:
        """The clock of the server is corrected."""
        self.clock.start += seconds
        self.clock_ahead, self.clock_set_at = seconds, self.clock.monotonic()

    async def do_car_sensor(self, works: bool) -> None:
        """The car's own sensor goes away, as cars that fall asleep do."""
        if self.plan["car"] == "none":
            return
        self.world.car_reading = round(self.charger.soc, 1) if works else None
        self.world.publish_car()
        if not works and self.charger.plugged and not any(
            when > self.plugged_at for when, _path in self.charger.requests[-3:]
        ):
            # Gone before Home Assistant asked the charger: nobody read this car.
            self.soc_known = False
        if works and self.charger.plugged and self.plan["car"] == "live" and self.typed_soc is None and (
            not self.typed_early
        ):
            # What it says now is as good as what it said at the plug-in.
            self.soc_known = True
            self.note_trouble("the car's sensor is back")

    async def do_fault(self, code: int) -> None:
        self.faulted = True
        now = self.clock.monotonic()
        if code:
            self.fault_hides_car, self.typed_in_fault = self.charger.plugged, False
        if code and self.charger.plugged and self.quick_swap and now - self.plugged_at < 40:
            self.swap_before_fault = self.left_after
        self.charger.app_command("fault", code)
        if not code and self.swap_before_fault is not None:
            # A car swapped seconds before a fault shows only in the polls of the
            # fault itself. No recording tells what the session counters are worth
            # there, so the integration leaves them alone and keeps the old car,
            # unless the clock is still behind when the fault is over.
            if self.charger.seconds + 90 >= self.swap_before_fault:
                self.soc_known = False
            self.swap_before_fault = None

    async def do_app(self, name: str, value: Any) -> None:
        """A change made at the charger or in its own app."""
        if name in ("schedule", "night_rate"):
            if self.charger.family == "legacy":
                return
            value = self.around_now(value)
            if value and self.charger.family == "reve":
                # The row of the app that holds it; the first unless said.
                value = (*value, 0)[: 4 if name == "night_rate" else 3]
            if self.charger.family == "reve":
                self.slow_until = self.clock.monotonic() + SLOW_SETTLE
        if name == "adaptive_current" and self.charger.family == "reve" and not (
            self.charger.has_manual_control or self.charger.adaptive and self.charger.charging
        ):
            # Older versions tell it only on the status page, read as rarely.
            self.slow_until = self.clock.monotonic() + SLOW_SETTLE
        if name == "stop" and not value:
            self.resumed = True
        self.just_set.pop({"current": "charging_current"}.get(name), None)
        if name in ("stop", "one"):
            if not value and not getattr(self.charger, "has_manual_control", True) and not (
                self.settled(90) and self.clock.monotonic() - self.stop_touched > 90
            ):
                # Older REVE does not tell its mode; a Stop too short to be seen
                # leaves it unknown.
                self.mode_unknown = True
            self.stop_touched = self.clock.monotonic()
            # Whether a Stop in the app also ends a One Charge is nowhere said.
            self.one_on = bool(value) if name == "one" else self.one_on
            self.wanted.pop("stop_charging", None)
            self.wanted.pop("one_charge", None)
        self.wanted.pop({"current": "charging_current", "schedule": "schedule_1_enabled"}.get(name), None)
        stopped = self.charger.stop
        self.charger.app_command(name, value)
        # On REVE the end of One Charge ends a Stop too: they are one setting.
        self.resumed = self.resumed or stopped and not self.charger.stop
        if name in ("stop", "one") and stopped and not self.charger.stop and self.stopped_at is not None:
            crossed_outage = self.net_lost_at >= self.limit_stop_at and not any(
                kind == "soc_limit_reached" and when >= self.limit_stop_at
                for when, kind, _data in self.world.events
            )
            if crossed_outage or self.clock.monotonic() - self.limit_stop_at < 90:
                # An external resume before HA sees its Stop is indistinguishable
                # from the original Stop having been lost. The retry still applies.
                self.stopped_at = None
        self.say("app", name, value)

    def around_now(self, value: list | None) -> tuple | None:
        """Turn [minutes from now, length, ...] into the charger's clock."""
        if value is None:
            return None
        start = int(self.charger.minute + value[0]) % 1440
        return (start, (start + value[1]) % 1440, *value[2:])

    async def do_ha(self, name: str, value: Any = None) -> None:
        """A control used in Home Assistant."""
        await self.do_together([[name, value]])

    async def do_together(self, commands: list) -> None:
        """Commands given one right after another, before the first is done."""
        if not self.world.loaded:
            return
        self.watch_writes(by_person=False)
        self.were_off = self.all_limits_off
        # A Stop of the SOC limit that was ignored earlier is not this command.
        self.charger.took_no_notice = False
        calls = []
        for name, value in commands:
            if name in ("charging_current", "limit_energy"):
                self.just_set[name] = (value, self.clock.monotonic(), False)
            if name in STOPS:
                self.stop_touched = self.clock.monotonic()
            calls.append(asyncio.ensure_future(self.world.call(name, value)))
            await asyncio.sleep(0.05)
        answers = await asyncio.gather(*calls)
        self.charger.tick()
        self.watch_writes(by_person=True, commands=commands)
        for (name, value), refusal in zip(commands, answers, strict=True):
            self.say("HA", name, value, refusal and refusal[:90])
            self.asked(name, value, refusal)
        self.charger.took_no_notice = False

    def asked(self, name: str, value: Any, refusal: str | None) -> None:
        if name.startswith(("reset_counter", "force_refresh")):
            self.last_reset = self.clock.monotonic()
            return
        # Until a poll confirms a command, what was read before it may return.
        self.asked_at[name] = self.clock.monotonic()
        if name == "initial_soc" and self.charger.fault:
            self.typed_in_fault = True
        if name == "one_charge" and not refusal:
            self.one_on = bool(value)
        if self.charger.family == "reve" and name == "stop_charging" and not value and (
            self.charger.one and not self.one_on
        ):
            self.fail("One Charge came back with the release of a Stop")
        if name == "stop_charging" and not value:
            # Even a release whose reply was lost may have reached the charger.
            self.resumed = True
        if name == "limit_disable_all" and value and (not refusal or self.all_limits_off):
            # The SOC limit goes off with the charger's yes, kept or not, and a
            # second time it changes nothing.
            self.limit_on = self.limit_on and self.were_off
            if self.clock.monotonic() - self.stop_to_announce < 40:
                # The SOC limit was off again before a poll showed its Stop.
                self.stop_to_announce = 0.0
            for other in [other for other in self.wanted if other.startswith("limit_")]:
                self.wanted.pop(other)
        if self.charger.took_no_notice and name in STOPS:
            # Older REVE does not tell its mode; it is inferred from the yes.
            self.mode_unknown = not getattr(self.charger, "has_manual_control", True)
        if name == "limit_energy" and refusal and self.typed_limit and self.same(
            self.charger.controls().get(name), value
        ):
            # The charger took it all the same, and Home Assistant sees it later,
            # unless the car leaves first: REVE forgets the limit with the plug.
            self.unseen_limit = self.typed_limit
            self.typed_limit = value
        ignored = self.charger.took_no_notice and name not in AT_HOME
        if refusal or ignored:
            self.wanted.pop(name, None)
            self.just_set.pop(name, None)
            return
        if name == "target_soc":
            self.target = float(value)
        elif name == "initial_soc":
            self.shown_soc = 0.0
            self.soc_known = abs(value - self.start_soc) < 0.5
            # Typed before Home Assistant saw the car , it gives way.
            seen = self.settled(90) and self.clock.monotonic() - self.plugged_at > 120
            self.typed_soc = float(value) if self.charger.plugged and seen else None
            self.typed_early = self.charger.plugged and not seen
        elif name == "limit_soc_enabled":
            if bool(value) != self.limit_on:
                self.stopped_at, self.resumed = None, False
            self.limit_on = bool(value)
        elif name == "limit_disable_all":
            pass
        else:
            if name == "stop_charging":
                self.wanted.pop("one_charge", None)
            if name == "limit_energy" and self.charger.family == "reve":
                self.typed_limit, self.limit_shown, self.unseen_limit = value, False, None
                self.last_store_change = self.clock.monotonic() if self.charger.controls()[
                    "limit_energy_enabled"
                ] else self.last_store_change
            if name == "limit_energy_enabled" and value and self.typed_limit:
                # Switched on with the value Home Assistant knows, also after an
                # error hid that the charger had taken another one.
                self.typed_limit = self.charger.controls().get("limit_energy") or self.typed_limit
            self.wanted[name] = value
            return
        self.last_store_change = self.clock.monotonic()

    async def do_show_in_hours(self) -> None:
        """Someone prefers hours in the settings of Last Session Duration."""
        if self.world.loaded:
            self.world.show_in("last_session_duration", "h")

    async def do_net(self, works: bool) -> None:
        self.charger.tick()
        self.charger.net = works
        if not works:
            self.net_lost_at = self.clock.monotonic()
        self.note_trouble("net", works)

    async def do_power(self, works: bool) -> None:
        charger = self.charger
        if works and not charger.power:
            charger.power_on()
            resumed = self.resumed
            # The charger starts a new session, and with it a new plug-in.
            self.new_plug_in()
            self.start_soc = charger.soc
            if resumed and self.stop_seconds < 150:
                # After a crash the new session looks like the one stopped so
                # early, and there a person had the last word: it may go on.
                self.resumed = True
            if self.stop_seconds < SWAP_UNSEEN and self.clock.monotonic() - self.limit_stop_at < 40:
                # Stopped, dark and back before one poll: the clock lost less than
                # it is trusted to, so the new session looks like a resumed one.
                self.resumed = True
                if not getattr(charger, "has_manual_control", True):
                    # Nor does older REVE tell that the Stop is over with the mode.
                    self.mode_unknown = True
            if self.plan["car"] != "live":
                # What a sleeping car said before the cut is older than the energy
                # counted since, unless Home Assistant restarted in the dark too.
                self.soc_known = self.soc_known and (
                    self.plan["car"] == "none"
                    or self.seen_plug and self.world.loaded and self.started_at < self.dark_from
                    # A session this short hides behind the clock of the next.
                    and self.cut_seconds > 90
                )
        elif not works and charger.power:
            charger.tick()
            self.cut_seconds = charger.seconds
            if self.clock.monotonic() - self.asked_at.get("initial_soc", float("-inf")) < 40:
                # Typed with no poll since: nothing says what was delivered by then.
                self.soc_known = False
            self.short_sessions += charger.seconds < 90
            if charger.plugged:
                if self.short_sessions > 1:
                    # Each hides behind the clock of the next, and so does its energy.
                    self.soc_known = False
                self.session_ends()
                if self.world.car_reading is None and self.clock.monotonic() - self.dark_from > 60:
                    # What went into the battery unseen is lost with the counters.
                    self.soc_known = False
            charger.power_off()
            self.power_cut_at = self.clock.monotonic()
            self.wanted.pop("one_charge", None)
            if self.clock.monotonic() - self.stop_to_announce < 90:
                # It went dark before a poll could show that the Stop worked.
                self.stop_to_announce = 0.0
        self.note_trouble("power", works)

    async def do_graphql(self, works: bool) -> None:
        if self.charger.family == "reve":
            self.charger.graphql = works
            self.note_trouble("graphql", works)

    async def do_settings(self, works: bool) -> None:
        """REVE answers the short questions but not the long one."""
        if self.charger.family == "reve":
            self.charger.settings = works
            self.settings_off_until = self.clock.monotonic() if works else float("inf")
            self.slow_until = self.clock.monotonic() + SLOW_SETTLE
            self.say("schedules and tariffs can be read", works)

    async def do_init_silent(self, silent: bool) -> None:
        self.charger.init_silent = silent
        self.note_trouble("the firmware page is silent", silent)
        if not silent and self.charger.family == "legacy":
            # 1.x is known by that page alone, and it is asked every five minutes.
            self.trouble += 300

    async def do_damage(self, kind: str | None, share: float = 1.0) -> None:
        self.charger.damage = (kind, share) if kind else None
        self.note_trouble("damage", kind)

    async def do_latency(self, seconds: float) -> None:
        self.charger.latency = seconds
        self.note_trouble("latency", seconds)

    async def do_slow_reads(self, seconds: float) -> None:
        self.charger.read_delay = seconds

    async def do_lose_replies(self, count: int) -> None:
        self.charger.lost_replies = count
        self.note_trouble("lost replies", count)

    async def do_miss_a_poll(self) -> None:
        """One reply is lost. Nothing may disappear for that."""
        self.observe()
        if not self.settled(90):
            return
        before = {
            name for name, state in self.world.entities().items() if state.state != "unavailable"
        }
        self.charger.missed_reads = 1
        asked = len(self.charger.requests)
        while len(self.charger.requests) < asked + 2:
            await self.run(5)
            entities = self.world.entities()
            gone = sorted(name for name in before if entities[name].state == "unavailable")
            if len(gone) > 5:
                self.fail("unavailable after one missed reply", gone[:4])
                break
        self.charger.missed_reads = 0
        self.note_trouble("one missed reply")

    async def do_last_poll_corrupt(self) -> None:
        """The charge ends, and the reply that says so carries impossible numbers."""
        if not (self.charger.charging and self.settled(90)):
            return
        await self.do_app("stop", True)
        self.charger.damage = ("absurd", 1.0)
        asked = len(self.charger.requests)
        while len(self.charger.requests) == asked:
            await self.run(1)
        await self.run(3)
        self.charger.damage = None
        self.note_trouble("the last poll was corrupt")
        # Home Assistant did see this charge end, and must keep what it knew.
        self.finish_seen = True

    async def do_until_stop(self) -> None:
        """Wait for the SOC limit to stop the charge; what follows comes seconds later."""
        stopped = self.stop_to_announce
        for _ in range(300):
            if self.stop_to_announce != stopped or not self.charger.charging:
                break
            await self.run(CHUNK)

    async def do_midway(self, commands: list) -> None:
        """Home Assistant reloads the integration while commands are on their way."""
        if not self.world.loaded:
            return
        for name, _value in commands:
            self.wanted.pop(name, None)
            self.just_set.pop(name, None)
            self.asked_at[name] = self.clock.monotonic()
            if name in STOPS:
                self.stop_touched = self.clock.monotonic()
                self.resumed = True
        calls = []
        for name, value in commands:
            calls.append(asyncio.ensure_future(self.world.call(name, value)))
            await asyncio.sleep(0.05)
        let_go, sent = self.clock.monotonic(), len(self.charger.writes)
        self.numbers_of = float("-inf")
        self.cut_at = self.clock.monotonic()
        if self.clock.monotonic() - self.finish_at < 90:
            self.finish_seen = False  # As in do_reload.
        self.note_trouble("reload in the middle of", *(name for name, _value in commands))
        await self.world.reload()
        await self.world.sleep(10)
        for when, key, value in self.charger.writes[sent:]:
            if key in ("evseEnabled", "chargingCommand") and self.charger.soc > self.target - 1:
                continue  # Set up again, the SOC limit stops at the target.
            # What was on the wire already may still arrive.
            if when > let_go + self.charger.latency:
                self.fail("sent after Home Assistant let go", key, value)
        self.seen_writes = len(self.charger.writes)
        for call in calls:
            call.cancel()
        await asyncio.gather(*calls, return_exceptions=True)

    async def do_look(self) -> None:
        """A look at the controls soon after a command, before the next poll."""
        await self.run(20)
        cut = self.clock.monotonic() - self.cut_at < 60
        if self.world.loaded and self.charger.power and self.charger.net and not cut:
            # Only what Home Assistant was asked for; the rest waits for a poll.
            self.check_controls({
                name: state for name, state in self.world.entities().items()
                if self.clock.monotonic() - self.asked_at.get(name, -999) < 60
            })

    async def do_mid_poll(self) -> None:
        """Wait until Home Assistant is in the middle of asking the charger."""
        asked = len(self.charger.requests)
        end = self.clock.monotonic() + 90
        while len(self.charger.requests) == asked and self.clock.monotonic() < end:
            await self.run(0.2)
        self.say("a poll is under way")

    async def do_freeze(self, seconds: float) -> None:
        """Home Assistant hangs with a reply in hand, before the sensors see it."""
        if self.world.hass is None or not self.world.loaded:
            return
        coordinator = self.world.entry.runtime_data.updater
        publish = coordinator.async_update_listeners

        def late() -> None:
            del coordinator.async_update_listeners
            self.clock.offset += seconds
            publish()

        coordinator.async_update_listeners = late
        end = self.clock.monotonic() + 90
        while "async_update_listeners" in vars(coordinator) and self.clock.monotonic() < end:
            await self.run(1)
        if vars(coordinator).pop("async_update_listeners", None) is None:
            self.say("Home Assistant froze", seconds)

    async def do_before_poll(self) -> None:
        """Wait until Home Assistant is about to ask, judging by its last two polls.

        A charger answers with the old setting for up to a second after a write.
        """
        polls: list[float] = []
        for when, _path in self.charger.requests[-12:]:
            if not polls or when - polls[-1] > 5:
                polls.append(when)
        if len(polls) > 1:
            left = 2 * polls[-1] - polls[-2] - self.clock.monotonic() - 0.4
            if 0 < left < 90:
                await self.run(left)
                self.say("a poll is about to start")

    async def do_type_soc(self, off_by: float = 0.0) -> None:
        """Someone reads the battery off the car's own screen and types it in."""
        if self.charger.plugged and self.world.loaded:
            await self.do_ha("initial_soc", round(self.start_soc + off_by, 1))

    start_soc = 0.0
    typed_soc: float | None = None
    typed_early = limit_shown = False
    left_after = 0.0
    limit_stop_at = last_reset = numbers_of = float("-inf")
    typed_limit: float | None = None
    unseen_limit: float | None = None

    async def do_ignore_writes(self, count: int) -> None:
        """The charger answers yes to the next commands and does nothing."""
        self.charger.ignored_writes = count
        self.note_trouble("ignored writes", count)

    async def do_zero_meters(self, count: int) -> None:
        # Three in a row are a real reset, so good readings come first.
        for _ in range(10):
            if self.charger.zero_meters:
                await self.run(130)
        if self.charger.zero_meters:
            return
        await self.run(130)
        self.charger.zero_meters = count
        self.note_trouble("zero meters", count)

    def note_trouble(self, *what: Any) -> None:
        self.trouble = self.clock.monotonic()
        self.say(*what)

    async def do_ha_down(self, crash: bool = False) -> None:
        if self.world.hass is None:
            return
        self.observe()
        self.note_blind_swap()
        if crash and self.clock.monotonic() - self.last_store_change < WRITTEN:
            await self.run(WRITTEN)
        if self.clock.monotonic() - self.last_reset < (90 if crash else 10):
            # A reset not yet seen is hidden once the counter has passed its old reading.
            self.lost_energy += 6.0
        if self.clock.monotonic() - self.plugged_at < 90:
            # Home Assistant loses what the car's sensor said at the plug-in.
            self.seen_plug = False
        since_plug = self.clock.monotonic() - self.plugged_at
        if self.quick_swap and since_plug < 40 and self.same_level or (
            self.clock.monotonic() - self.started_at < 60 and self.last_reset > self.plugged_at - 600
        ):
            # Two restarts follow a swap that a reset of counter A already hides.
            self.soc_known = False
        if self.quick_swap and (
            since_plug < 40 and self.left_after < 64
            or crash and 40 <= since_plug < SAVED and self.left_after < 124
        ):
            # The clock is trusted to a minute over a restart.
            self.mode_unknown = True
        if crash and since_plug < SAVED and self.charger.plugged and self.charger.sessions and (
            not self.charger.sessions[-1]["energy"]
        ):
            # Two cars in turn waited for their charge: the saved record is of the first.
            self.soc_known = False
        if crash and not self.seen_plug and self.last_seen is None and self.clock.monotonic() - self.unplugged_at < SAVED:
            if self.charger.sessions:
                # It saw the last car leave but had not saved that.
                left = max(0.0, self.left_after - SAVED)
                self.last_seen = (self.unplugged_at, left, self.charger.sessions[-1]["cost"])
        if crash:
            # Values shown since the last save go with it; a first charge entirely.
            self.sessions_shown.clear()
        if self.clock.monotonic() - self.finish_at < (SAVED if crash else 90):
            self.finish_seen = False
        self.shown_soc = 0.0
        self.numbers_of = float("-inf")
        self.shown_controls.clear()
        self.note_trouble("Home Assistant crashes" if crash else "Home Assistant stops")
        self.down_at, self.crashed = self.clock.monotonic(), crash
        await self.world.stop(crash=crash)

    clock_ahead, clock_set_at = 0.0, float("-inf")

    def watch_corrected_clock(self) -> None:
        """Accept the one correction that looks like another car.

        Over a restart only the server's clock tells how long ago the last saved
        reading was. Counter A tells the same charge from the next, unless it was
        reset in it or the charge had hardly begun.
        """
        unsaved = SAVED if self.crashed else 60
        if self.clock_ahead <= 120 or self.clock_set_at < self.down_at - unsaved or not self.charger.plugged:
            return
        taken = self.charger.energy * (1 - unsaved / max(self.charger.seconds, unsaved))
        if taken < 0.3 or self.last_reset > self.plugged_at:
            self.soc_known = False
            self.mode_unknown = self.record_hidden = True
            self.unseen_cost += self.charger.cost

    def watch_lost_start(self) -> None:
        """Accept REVE's estimate without what a cut session took, unsaved in a crash.

        Counter A gives that energy back, unless it was reset in the same minutes.
        """
        if self.charger.family == "reve" and self.crashed and (
            min(self.last_reset, self.power_cut_at) > max(self.plugged_at, self.down_at - SAVED)
        ):
            self.soc_known = False

    async def do_ha_up(self) -> None:
        if self.world.hass is None:
            self.watch_corrected_clock()
            self.watch_lost_start()
            # It never comes back in less: by then the charger shows the last command.
            await self.run(max(0.0, RESTART - (self.clock.monotonic() - self.down_at)))
            self.note_trouble("Home Assistant starts")
            self.started_at = self.clock.monotonic()
            self.started_dark = not (self.charger.power and self.charger.net)
            await self.world.start()
            if self.readable and self.stop_seconds < 64 and (
                0 <= self.power_cut_at - self.limit_stop_at < 40
                and self.started_at - self.limit_stop_at < 100
            ):
                # Stopped, cut and restarted within one minute between two readings:
                # less than that tells nothing, so the new session looks resumed.
                self.resumed = True

    async def do_reload(self) -> None:
        if self.world.loaded:
            # Nobody gets from a control to the options in less.
            for name, when in self.asked_at.items():
                least = RESTART if name == "limit_disable_all" else 3.0
                await self.run(max(0.0, when + least - self.clock.monotonic()))
            self.note_trouble("reload")
            self.reloaded_at = self.clock.monotonic()
            if self.quick_swap and self.reloaded_at - self.plugged_at < 40 and self.left_after < 64:
                self.mode_unknown = True  # As over a restart.
            self.numbers_of = float("-inf")
            if self.clock.monotonic() - self.finish_at < 90:
                self.finish_seen = False
            if self.clock.monotonic() - self.power_cut_at < 600:
                # What the battery held before a power cut may take a second to come back.
                self.shown_soc = 0.0
            await self.world.reload()

    # -- the full comparison with the charger

    slow_until = 0.0

    def new_tariff(self, seconds: float) -> bool:
        """Whether the price changed by the clock within these last seconds."""
        window, minute = self.charger.night_rate, self.charger.minute
        return bool(window) and in_window(minute, *window[:2]) != in_window(
            (minute - seconds / 60) % 1440, *window[:2]
        )

    async def do_check(self) -> None:
        if self.world.loaded and self.charger.zero_meters:
            await self.run(400)
        if not self.visible:
            return
        await self.run(max(0.0, self.slow_until - self.clock.monotonic()))
        await self.run(max(0.0, SETTLE - (self.clock.monotonic() - self.trouble)))
        # The last change needs one idle poll to show, whoever made it.
        await self.run(130)
        for _ in range(5):
            changes = self.charger.transitions
            if changes and self.clock.monotonic() - changes[-1][0] < 130 or self.new_tariff(130):
                await self.run(130)
        if not self.settled():
            return
        entities = self.world.entities()
        self.check_state(entities)
        self.check_session(entities)
        if not getattr(self.charger, "settings", True):
            # Schedules and tariffs may be missing now, but nothing else.
            self.check_presence(entities)
            return
        self.check_controls(entities)
        self.check_readings(entities)
        self.check_battery(entities)
        self.check_meters(entities)
        self.check_events()
        self.check_presence(entities)
        self.snapshots.append(self.snapshot(entities))
        self.frame(settled=True)
        await self.check_quiet()

    def show(self, entities: dict, name: str, truth: Any, tolerance: float | None = None) -> None:
        state = entities.get(name)
        if state is None:
            return
        shown = state.state
        if state.attributes.get("unit_of_measurement") == "h":
            shown = (number(shown) or 0.0) * 3600
        if tolerance is not None:
            right = near(shown, truth, tolerance)
        elif isinstance(truth, bool):
            right = shown == ("on" if truth else "off")
        else:
            right = shown in truth
        if not right:
            self.fail(f"wrong {name}", shown, truth)

    def check_state(self, entities: dict) -> None:
        charger = self.charger
        names = STATE_NAMES[charger.state]
        if charger.family == "legacy" and (charger.stop or charger.state == COMPLETE):
            names = ("Standby", "Connected", "Charge Complete", "Paused")
        self.show(entities, "state", names)
        if charger.fault:
            return
        self.show(entities, "session_active", charger.state in (CHARGING, PAUSED))
        if not (charger.family == "legacy" and charger.stop):
            self.show(entities, "car_connected", charger.plugged)
        for name in ("adaptive_mode", "adaptive_charging"):
            self.show(entities, name, (ADAPTIVE[charger.adaptive],))
        reason = self.true_reason()
        if reason:
            self.show(entities, "not_charging_reason", (reason,))

    def true_reason(self) -> str | None:
        charger = self.charger
        if charger.family == "legacy" or charger.fault or not getattr(charger, "settings", True):
            return None
        if charger.charging:
            return "Charging"
        if not charger.plugged:
            return "Cable Not Connected"
        if charger.stop:
            # A car that stopped by itself first reads as a finished charge.
            return None if charger.full or self.car_waited else REASONS[1]
        if self.car_waited:
            # It paused by itself, which looks like a finished charge.
            return None
        if charger.substate == 0:
            return "Charge Complete" if charger.state == COMPLETE else "Waiting for Car"
        if charger.full or charger.family == "reve" and charger.limit:
            return None
        return "Waiting for Schedule" if charger.substate == 9 else REASONS.get(charger.substate)

    def check_session(self, entities: dict) -> None:
        charger = self.charger
        if charger.plugged:
            self.show(entities, "session_energy", charger.energy, 0.35)
            self.show(entities, "session_cost", charger.cost, 1.7)
        elif self.finish_seen and not self.faulted and charger.sessions[-1]["energy"] > 0.2:
            last = charger.sessions[-1]
            self.show(entities, "last_session_energy", last["energy"], 0.13)
            self.show(entities, "last_session_cost", last["cost"], 0.7)
            if not last["blinked"]:
                self.show(entities, "last_session_duration", last["seconds"], 95)
        records = getattr(charger, "records", None)
        # The record is read again once a fault that hid the unplug is over.
        if records and charger.sessions[-1]["seconds"] > BLINK and not charger.fault and not (
            # Out and in again so early in a charge that the clock hides it.
            self.record_hidden or self.quick_swap and self.left_after < 240
        ):
            self.show(entities, "last_session_min_voltage", records[-1]["minVoltageA"], 0.01)
            self.show(entities, "last_session_max_voltage", records[-1]["maxVoltageA"], 0.01)

    def check_controls(self, entities: dict) -> None:
        for name, truth in self.charger.controls().items():
            state = entities.get(name)
            if state is None or state.state == "unavailable" or name == "manual_mode" and self.mode_unknown:
                continue
            if isinstance(truth, bool):
                self.show(entities, name, truth)
            elif isinstance(truth, str):
                self.show(entities, name, (truth,))
            elif not name.startswith("limit_") or truth:
                self.show(entities, name, truth, 0.06)
        truths = self.charger.controls()
        if self.typed_limit is not None and not truths.get("limit_energy_enabled"):
            # REVE has nowhere to keep it, so Home Assistant does.
            self.show(entities, "limit_energy", self.typed_limit, 0.06)
        for name, value in self.wanted.items():
            if name in truths and not self.same(truths[name], value):
                self.fail(f"{name} undone", value, truths[name])
        self.show(entities, "target_soc", self.target, 0.0)
        self.show(entities, "limit_soc_enabled", self.limit_on)

    @staticmethod
    def same(truth: Any, value: Any) -> bool:
        if truth is None:
            return False
        if isinstance(truth, bool):
            return truth == bool(value)
        if isinstance(truth, str):
            return truth == value
        return near(value, truth, 0.06)

    def check_readings(self, entities: dict) -> None:
        for name, truth in self.charger.readings().items():
            # Slow readings keep to a grid, so they may trail by a step.
            self.show(entities, name, truth, max(0.21, 0.03 * truth))

    def check_battery(self, entities: dict) -> None:
        charger = self.charger
        if self.typed_soc is not None:
            # A person knows better than the car's sensor, until the next plug-in.
            self.show(entities, "initial_soc", self.typed_soc, 0.06)
        if not (self.soc_known and charger.charging and charger.energy > 0.2):
            return
        self.show(entities, "soc_percent", charger.soc, 1.6)
        if charger.soc < self.target - 3 and not self.may_be_cut_short():
            # A charge that only just fits a window ends today or tomorrow: a
            # percent decides, so the truth is a range.
            truths = [self.forecast(self.target + step) for step in (-1, 0, 1)]
            if None in truths:
                return
            soonest, seconds, latest = (when for when, _cost in truths)
            cheapest, cost, dearest = (money for _when, money in truths)
            finish = entities.get("charging_finish_time")
            if finish is None or finish.state in ("unknown", "unavailable"):
                self.fail("no finish time", finish and finish.state)
            else:
                shown = datetime.fromisoformat(finish.state).timestamp() - self.clock.time()
                spare = max(900, 0.08 * seconds)
                if not soonest - spare < shown < latest + spare:
                    self.fail("wrong charging_finish_time", round(shown), round(seconds))
            # Documented: the forecast knows only the first two rates of REVE.
            if not (charger.night_rate and charger.night_rate[3:] > (1,)):
                spare = max(3.0, 0.08 * cost, cost - cheapest, dearest - cost)
                self.show(entities, "cost_to_target_soc", cost, spare)

    def may_be_cut_short(self) -> bool:
        charger = self.charger
        controls = charger.controls()
        # Documented: a third or later schedule of REVE leaves no forecast.
        if getattr(charger, "row", 0) > 1:
            return True
        return bool(
            controls.get("limit_energy_enabled") or controls.get("limit_time_enabled") or charger.one
            or getattr(charger, "manual", False)
        )

    def forecast(self, target: float) -> tuple[float, float] | None:
        """Let a copy of the charger run on alone until the target."""
        clock = Clock(self.clock.start)
        clock.offset = begin = self.clock.offset
        twin = copy.copy(self.charger)
        twin.clock, twin.transitions, twin.finishes = clock, [], []
        cost = twin.cost
        while twin.soc < min(target, 99.9):
            clock.offset += 60
            twin.tick()
            if clock.offset - begin > 5 * 86400:
                return None
        return clock.offset - begin, twin.cost - cost

    lost_energy = 0.0

    def check_meters(self, entities: dict) -> None:
        charger = self.charger
        for index, letter in enumerate("ab"):
            self.show(entities, f"counter_{letter}_energy", charger.meters[index], 0.35)
            self.show(entities, f"counter_{letter}_cost", charger.meter_costs[index], 1.7)
        self.show(entities, "total_energy", charger.total, 0.35)
        spent = charger.spent
        now = {name: meter.sum for name, meter in self.meters.items()}
        if self.meter_start is None:
            self.meter_start = {
                "energy": charger.total, "counted": charger.counted, "cost": spent, **now
            }
            self.unseen_cost = self.lost_energy = 0.0
            return
        start = self.meter_start
        energy, cost = charger.total - start["energy"], spent - start["cost"]
        counted = charger.counted - start["counted"]
        for name, truth in (
            ("total_energy", energy), ("counter_a_energy", counted), ("counter_b_energy", energy),
        ):
            if name in start and name in now:
                self.statistic(name, now[name] - start[name], truth, 0.7, self.lost_energy)
        for name in ("counter_a_cost", "counter_b_cost"):
            if name in start and name in now:
                self.statistic(name, now[name] - start[name], cost, 3.5, 5 * self.lost_energy)
        if "session_cost" in start:
            self.statistic(
                "session_cost", now["session_cost"] - start["session_cost"], cost, 3.5,
                self.unseen_cost,
            )

    def statistic(self, name: str, shown: float, truth: float, tolerance: float, slack: float) -> None:
        tolerance += 0.02 * abs(truth)
        if not truth - tolerance - slack <= shown <= truth + tolerance:
            self.fail(f"wrong statistics of {name}", round(shown, 2), round(truth, 2))
            self.meter_start = None

    def check_events(self) -> None:
        """Between two undisturbed checks every change of state is announced once."""
        now = self.clock.monotonic()
        if self.stop_to_announce > self.started_at and not any(
            name == "soc_limit_reached" and when > self.stop_to_announce - 60
            for when, name, _data in self.world.events
        ):
            self.fail("SOC stop not announced")
        self.stop_to_announce = 0.0
        mark = (now, len(self.charger.transitions), len(self.world.events), len(self.charger.finishes))
        before, self.event_mark = self.event_mark, mark
        if before is None or self.trouble >= before[0] or self.charger.family == "legacy":
            return
        changes = self.charger.transitions[before[1]:mark[1]]
        moments = [when for when, _old, _new in changes] + [now]
        too_quick = any(later - earlier < 90 for earlier, later in pairwise(moments))
        if too_quick or any(ERROR in change[1:] for change in changes):
            return
        expected = {
            "car_connected": sum(old == STANDBY for _when, old, _new in changes),
            "car_disconnected": sum(new == STANDBY for _when, _old, new in changes),
            "charging_started": sum(new == CHARGING for _when, _old, new in changes),
            "charging_finished": sum(old == CHARGING for _when, old, _new in changes),
        }
        events = self.world.events[before[2]:]
        heard = Counter(name for _when, name, _data in events)
        ends = self.charger.finishes[before[3]:]
        told = [data for _when, name, data in events if name == "charging_finished"]
        for (when, energy), data in zip(ends, told, strict=False):
            # REVE forgets the session with the plug, so its last poll must do.
            spare = 0.08 if data["reason"] == "unplugged" else 0.012
            if when < self.settings_off_until + 60:
                # Accepted: when the long question with the schedules fails, REVE is
                # not asked for the short one for a minute either, to spare a server
                # in trouble. The end may miss that minute and one poll, never gain.
                energy = min(energy, max(data["session_energy_kwh"], energy - self.charger.kilowatts * 90 / 3600))
            if not near(data["session_energy_kwh"], energy, spare):
                self.fail("wrong energy in charging_finished", data["session_energy_kwh"], round(energy, 3))
        for name, count in expected.items():
            if heard[name] != count:
                self.fail(f"event {name}", heard[name], count)

    def check_presence(self, entities: dict) -> None:
        gone = {name for name, state in entities.items() if state.state == "unavailable"}
        if self.missing is None:
            self.missing = gone
        new = {
            name for name in gone - self.missing
            if not name.startswith(("limit_", "charging_finish_time", "session_m", "one_charge"))
        }
        if not getattr(self.charger, "settings", True):
            # Without the schedules and tariffs, a Stop must still be possible.
            new &= {"stop_charging", "state", "session_energy", "charging_current"}
        if new:
            self.fail("unavailable", sorted(new))

    async def check_quiet(self) -> None:
        """A charger that does nothing writes next to nothing to the recorder."""
        if self.charger.charging or self.charger.state == PAUSED:
            return
        before = len(self.world.changes)
        transitions = len(self.charger.transitions)
        await self.run(600)
        if self.charger.charging or len(self.charger.transitions) != transitions:
            return
        names = Counter(entity_id for _when, entity_id, _state in self.world.changes[before:])
        if sum(names.values()) > 14:
            self.fail("too many recorder writes", names.most_common(4))
        polls = [when for when, _path in self.charger.requests if when > self.clock.monotonic() - 600]
        if len(polls) > 90:
            self.fail("too many requests", len(polls))

    def snapshot(self, entities: dict) -> dict[str, Any]:
        return {
            "minute": self.clock.minutes,
            "states": {name: state.state for name, state in sorted(entities.items())},
        }

    frames: list[dict[str, Any]] | None = None

    def frame(self, *, settled: bool = False) -> None:
        """Everything the dashboard card is given at this moment, and the truth."""
        if self.frames is None or self.world.hass is None:
            return
        card = self.world.ask("card_entities")
        if card is None:
            return
        charger = self.charger
        states = self.world.hass.states
        names = card["entities"]
        since = self.clock.monotonic() - 172_800
        history = {}
        for name in ("state", "stop_charging"):
            entity_id = names.get(name)
            history[entity_id] = [
                {"s": state.state, "lu": state.last_changed.timestamp()}
                for when, changed, state in self.world.changes
                if changed == entity_id and state and when > since
            ][-40:]
        silent = self.dark_since is not None and self.clock.monotonic() - self.dark_since > 900
        self.frames.append({
            "step": self.at, "minute": self.clock.minutes, "now": self.clock.time() * 1000,
            "card": card, "history": history,
            "schedules": self.world.ask("reve_schedules") if card.get("reve") else None,
            "states": {
                state.entity_id: state.as_dict() for entity_id in names.values()
                if (state := states.get(entity_id))
            },
            "truth": {
                "settled": settled, "silent": silent, "charging": charger.charging,
                "plugged": charger.plugged, "stop": charger.stop, "fault": bool(charger.fault),
                "current": charger.current, "target": self.target,
                "soc": charger.soc if self.soc_known and charger.energy > 0.2 else None,
            },
        })

    def check_log(self) -> None:
        for level, text in self.world.log.rows:
            if not any(known in text for known in OUTAGE_LOGS) and (level == "ERROR" or "Error" in text):
                self.fail("logged", text[:300])

    # -- all of it

    async def live(self) -> None:
        await self.world.start()
        await self.run(120)
        for self.at, (name, *args) in enumerate(self.plan["steps"]):
            await getattr(self, f"do_{name}")(*args)
            self.charger.tick()
            if name != "check":
                self.frame()
        self.check_log()


def world_options(plan: dict[str, Any]) -> dict[str, Any]:
    data = {
        "host": HOST, "username": "user", "password": "pass", "scheme": "http", "phases": 1,
        "model": "16A", "soc_mode": "advanced", "initial_soc": 40.0, "target_soc": 80.0,
        "battery_capacity": plan.get("capacity", 50.0), "soc_correction": 0.0,
    }
    if plan["family"] == "reve":
        data["firmware_family"] = "reve"
    if plan["car"] != "none":
        data["external_soc_entity"] = CAR_SENSOR
    return {"data": data, "car": plan["car"] != "none"}


class Stuck(KeyboardInterrupt):
    """Home Assistant did not come back from a calculation."""


def _stuck(*_args: Any) -> None:
    raise Stuck


def run_life(plan: dict[str, Any]) -> dict[str, Any]:
    """Live one plan through. The result is plain JSON."""
    random.seed(0)
    signal.signal(signal.SIGPROF, _stuck)
    lives: list[Life] = []
    options = {key: plan[key] for key in ("version", "capacity", "pauses") if plan.get(key)}

    async def scenario(world: World) -> None:
        world.car_reading = 40.0 if plan["car"] != "none" else None
        life = Life(world, plan)
        life.frames = [] if plan.get("frames") else None
        lives.append(life)
        await life.live()

    error = None
    try:
        run_world(
            scenario, lambda clock: FAMILIES[plan["family"]](clock, **options), **world_options(plan)
        )
    except Stuck:
        error = "Home Assistant hangs"
    except Exception as err:  # noqa: BLE001 - a crash of the integration is a finding
        error = repr(err)
    finally:
        signal.setitimer(signal.ITIMER_PROF, 0)
    if not lives:
        raise RuntimeError(f"Home Assistant did not start: {error}")
    life = lives[0]
    if error:
        life.fail("crashed", error[:400])
    result = {
        "failures": life.failures,
        "trace": life.trace,
        "snapshots": life.snapshots,
        "commands": [[key, value] for _when, key, value in life.charger.writes],
        "events": [[name, data.get("reason")] for _when, name, data in life.world.events],
    }
    if life.frames is not None:
        result["frames"] = life.frames
    return json.loads(json.dumps(result, default=encode))


def encode(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else str(value)
