"""Random lives. The same seed gives the same life on every version."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

VERSIONS = {
    "classic": [None],
    "legacy": ["1.51"],
    "reve": ["REVE_PLUS_1.0.0", "REVE_PLUS_1.0.5"],
}
SHORT, LONG = (20, 70, 400), (20, 70, 400, 4000)


class Author:
    """Writes one life step by step, following it just enough to make sense."""

    def __init__(self, seed: int, family: str) -> None:
        self.rng = random.Random(f"{family}-{seed}")
        self.family = family
        self.plugged = False
        self.steps: list[list[Any]] = []

    def add(self, *step: Any) -> None:
        self.steps.append(list(step))

    def wait(self, *choices: float) -> None:
        # Never quite the same: many bugs live in a second between two readings.
        self.add("wait", round(self.rng.choice(choices) * self.rng.uniform(0.8, 1.2), 1))

    def plug(self) -> None:
        self.plugged = True
        soc = round(self.rng.uniform(20, 90), 1)
        self.add("plug", soc)
        self.typed_soc = soc

    typed_soc = 40.0

    def unplug(self) -> None:
        self.plugged = False
        self.add("unplug")

    def write(self) -> dict[str, Any]:
        rng = self.rng
        car = rng.choices(["live", "rare", "none"], [6, 2, 2])[0]
        version = rng.choice(VERSIONS[self.family])
        self.add("latency", rng.choice([0.1, 0.1, 0.1, 0.8, 1.5]))
        self.add("slow_reads", rng.choice([0, 0, 0, 0, 3.0]))
        self.add("ha", "limit_soc_enabled", True)
        self.faults = rng.choice([0, 1, 2, 2])
        for _ in range(rng.randint(8, 16)):
            self.act(car)
            self.add("check")
        plan = {"family": self.family, "car": car, "steps": self.steps}
        if version:
            plan["version"] = version
        if rng.random() < 0.6:
            # A plug-in hybrid: it reaches its target within the hour.
            plan["capacity"] = 12.0
        return plan

    def act(self, car: str) -> None:
        rng = self.rng
        if not self.plugged and rng.random() < 0.6:
            self.plug()
            if car == "none":
                self.wait(5, 40)
                self.add("ha", "initial_soc", self.typed_soc)
            self.wait(40, 300, 3600)
            return
        actions = [self.sleep] * 4 + [self.person] * 4 + [self.at_charger] * 3 + [self.schedule]
        if self.plugged:
            actions += [self.leave] * 2
        if self.faults:
            actions += [self.fault] * 5
        rng.choice(actions)()

    def sleep(self) -> None:
        self.wait(300, 1800, 7200)

    def leave(self) -> None:
        self.unplug()
        self.wait(20, 90, 900)

    def person(self) -> None:
        """Someone uses Home Assistant."""
        rng = self.rng
        if rng.random() < 0.35:
            # The moments that matter: a poll about to start, or under way.
            self.add(rng.choice(["before_poll", "before_poll", "mid_poll"]))
        choice = rng.choice(
            ["stop", "release", "release", "target", "one", "limit", "all", "current", "energy", "many",
             "reset", "mid_poll"]
        )
        if choice in ("stop", "release"):
            self.add("ha", "stop_charging", choice == "stop")
        elif choice == "target":
            self.add("ha", "target_soc", rng.choice([50, 60, 70, 80, 90, 95]))
        elif choice == "one":
            self.add("ha", "one_charge", rng.random() < 0.7)
        elif choice == "limit":
            self.add("ha", "limit_soc_enabled", rng.random() < 0.6)
        elif choice == "all" and self.family == "classic":
            self.add("ha", "limit_disable_all", True)
            self.wait(5, 200)
            if rng.random() < 0.5:
                self.add("before_poll")
            self.add("ha", "limit_disable_all", False)
            self.add("ha", "limit_soc_enabled", True)
        elif choice == "mid_poll":
            self.changes_of_mind()
        elif choice == "reset":
            self.add("ha", rng.choice(["reset_counter_a", "reset_counter_b"]))
            if rng.random() < 0.4:
                self.wait(5, 60)
                self.add("ha_down", True)
                self.add("ha_up")
        elif choice == "current":
            self.add("ha", "charging_current", rng.choice([8, 10, 12, 16]))
        elif choice == "energy" and self.family != "legacy":
            self.add("ha", "limit_energy", rng.choice([5, 10, 20]))
            if rng.random() < 0.7:
                self.add("ha", "limit_energy_enabled", rng.random() < 0.6)
        else:
            self.add("together", [
                ["stop_charging", True], ["stop_charging", False],
                ["charging_current", rng.choice([8, 10, 16])],
            ][: rng.randint(2, 3)])
        self.wait(5, 200, 1800)

    def changes_of_mind(self) -> None:
        """Commands that land while Home Assistant is reading older settings."""
        first, *rest = self.rng.choice([
            [["one_charge", True], ["stop_charging", True], ["one_charge", False]],
            [["stop_charging", True], ["stop_charging", False]],
            [["limit_energy", 7], ["limit_energy_enabled", False], ["limit_energy_enabled", True]],
        ][: 2 if self.family == "legacy" else 3])
        if rest[1:]:
            self.add("ha", *first)
            self.wait(100)
            first, *rest = rest
        self.add("mid_poll")
        self.add("ha", *first)
        self.wait(3)
        for command in rest:
            self.add("ha", *command)

    def at_charger(self) -> None:
        """Someone uses the charger or its own app."""
        rng = self.rng
        name = rng.choice(["stop", "stop", "stop", "one", "current", "adaptive", "adaptive_current"])
        value = {"current": rng.choice([8, 12, 16]), "adaptive_current": rng.choice([7, 9, 11]), "adaptive": rng.choice([0, 1, 4 if self.family == "legacy" else 2])}.get(
            name, rng.random() < 0.5
        )
        self.add("app", name, value)
        self.wait(15, 90, 600)

    def schedule(self) -> None:
        rng = self.rng
        window = rng.choice([None, [-30, 120], [-300, 420], [60, 480], [300, 600]])
        if window and self.family == "reve":
            window = [*window, rng.choice([0, 0, 2])]
        self.add("app", "schedule", window)
        if rng.random() < 0.5:
            rate = rng.choice([None, [-60, 480, 2.16], [120, 480, 2.16]])
            if rate and self.family == "reve":
                rate.append(rng.choice([0, 2]))
            self.add("app", "night_rate", rate)
        if rng.random() < 0.3:
            # Someone keeps turning the current up and down all the while.
            for amps in (8, 10, 12, 14, 16):
                self.add("ha", "charging_current", amps)
                self.wait(200)
        self.wait(100, 900)

    def fault(self) -> None:
        """Something breaks for a while, and life goes on meanwhile."""
        rng = self.rng
        self.faults -= 1
        kinds = ["net", "power", "down", "down", "crash", "reload", "lose", "slow", "damage", "car", "error", "car_waits", "miss", "last"]
        # An Eveus charger may ignore a command, a REVE one is not known to.
        kinds += ["graphql"] * 3 if self.family == "reve" else ["ignore"]
        kinds += ["init"] if self.family == "legacy" else []
        kind = rng.choice(kinds)
        if kind == "reload":
            self.add("reload")
        elif kind == "lose":
            self.add("lose_replies", 1)
            self.add("ha", "stop_charging", rng.random() < 0.5)
            self.add("lose_replies", 0)
        elif kind == "last":
            self.add("last_poll_corrupt")
        elif kind == "init":
            # Home Assistant starts before it can learn the firmware.
            self.add("init_silent", True)
            self.add("ha_down")
            self.add("ha_up")
            self.wait(60, 400)
            self.add("init_silent", False)
            self.wait(400)
        elif kind == "miss":
            self.add("miss_a_poll")
        elif kind == "ignore":
            self.add("ignore_writes", 1)
            self.add("ha", *rng.choice([("stop_charging", True), ("charging_current", 9)]))
            self.add("ignore_writes", 0)
        elif kind == "car":
            self.add("car_sensor", False)
            self.meanwhile(rng.choice(LONG))
            if self.plugged and rng.random() < 0.6:
                self.add("type_soc", rng.choice([0, 0, 6]))
                self.wait(100, 1800)
            self.add("car_sensor", True)
        else:
            begin, end, times = {
                "net": (["net", False], ["net", True], LONG),
                "power": (["power", False], ["power", True], LONG),
                "down": (["ha_down"], ["ha_up"], (20, 60, 900, 9000)),
                "crash": (["ha_down", True], ["ha_up"], (20, 60, 900, 9000)),
                "error": (["fault", 6], ["fault", 0], (300, 900)),
                "car_waits": (["car_ready", False], ["car_ready", True], (300, 4000)),
                "slow": (["latency", 3.0], ["latency", 0.1], (300,)),
                "graphql": (["graphql", False], ["graphql", True], LONG),
                "damage": (
                    ["damage", rng.choice(["timeout", "error", "garbage", "cut", "partial", "page", "absurd"]),
                     rng.choice([0.4, 1.0])],
                    ["damage", None], SHORT,
                ),
            }[kind]
            self.add(*begin)
            self.meanwhile(rng.choice(times))
            if kind == "power" and rng.random() < 0.5:
                self.add("zero_meters", rng.choice([1, 2]))
            self.add(*end)
        self.wait(20, 120)

    def meanwhile(self, seconds: float) -> None:
        rng = self.rng
        self.add("wait", round(seconds * rng.uniform(0.1, 0.6)))
        if rng.random() < 0.45:
            if not self.plugged:
                self.plug()
            else:
                hidden = rng.choice(["replug", "unplug", "stop", "resume"])
                if hidden in ("stop", "resume"):
                    self.add("app", "stop", hidden == "stop")
                else:
                    self.unplug()
                    if hidden == "replug":
                        self.wait(30, 200)
                        self.plug()
        self.add("wait", round(seconds * 0.4))


# Most bugs users met were of one shape: something happened while something else
# was wrong, and the charge stood in a certain way. Chance seldom brings the
# three together, so every second life is built of such scenes. The pairs of
# trouble and event are gone through in turn; the state and the timing are drawn.
STATES = {
    "no car": [],
    "one charge ended": [["plug", 40], ["wait", 1200], ["unplug"], ["wait", 100]],
    "just plugged in": [["plug", 40], ["wait", 60]],
    "charging": [["plug", 40], ["wait", 1500]],
    "second charge": [
        ["app", "current", 8], ["plug", 40], ["wait", 1800], ["unplug"], ["wait", 100],
        ["app", "current", 16], ["plug", 45], ["wait", 1200],
    ],
    "near the target": [["plug", 78], ["wait", 200]],
    "stopped at the target": [["plug", 78], ["until_stop"]],
    "above the target": [["plug", 84], ["wait", 100]],
    "stopped": [["plug", 40], ["wait", 300], ["ha", "stop_charging", True], ["wait", 60]],
    "stopped at the charger": [["plug", 40], ["wait", 300], ["app", "stop", True], ["wait", 60]],
    "one charge": [["plug", 40], ["wait", 200], ["ha", "one_charge", True], ["wait", 100]],
    "a limit typed, off": [["plug", 40], ["wait", 200], ["ha", "limit_energy", 12], ["wait", 60]],
    "a limit on": [
        ["plug", 40], ["wait", 200], ["ha", "limit_energy", 12], ["ha", "limit_energy_enabled", True], ["wait", 60],
    ],
    "counter reset": [["ha", "reset_counter_a"], ["ha", "reset_counter_b"], ["plug", 40], ["wait", 1200]],
    "level typed in": [["car_sensor", False], ["plug", 40], ["wait", 200], ["type_soc", 6], ["wait", 300]],
    "level read off the car": [["car_sensor", False], ["plug", 40], ["wait", 200], ["type_soc"], ["wait", 900]],
    "waiting for a schedule": [["app", "schedule", [60, 480]], ["plug", 40], ["wait", 900]],
    "stopped at the target long ago": [["plug", 84], ["until_stop"], ["wait", 900]],
    "a SOC limit on, all others off": [
        ["ha", "limit_disable_all", True], ["wait", 100], ["ha", "limit_soc_enabled", True], ["plug", 40], ["wait", 300],
    ],
    "stopped and resumed": [
        ["plug", 40], ["wait", 900], ["ha", "stop_charging", True], ["wait", 60], ["ha", "stop_charging", False],
        ["wait", 60],
    ],
    "adaptive charge": [["app", "adaptive", 1], ["plug", 40], ["wait", 280]],
}
ZEROS = [["power", False], ["wait", 40], ["zero_meters", 2], ["power", True], ["wait", 40]]
# What is wrong: how it begins, how long it may last, how it ends.
TROUBLES: dict[str, tuple[list, tuple[float, ...], list]] = {
    "none": ([], (20, 300, 1500), []),
    "a poll is due": ([["before_poll"]], (0, 3), []),
    "a poll is under way": ([["mid_poll"]], (0, 3), []),
    "a slow poll is under way": ([["slow_reads", 3.0], ["mid_poll"]], (0, 1), [["wait", 3], ["slow_reads", 0]]),
    "a reply is lost": ([], (0, 5), [["miss_a_poll"]]),
    "no network": ([["net", False]], (60, 400, 4000), [["net", True]]),
    "no power": ([["power", False]], (60, 400, 4000), [["power", True]]),
    "boots with zero meters": ([["power", False]], (40, 400), [["zero_meters", 2], ["power", True]]),
    "boots again and again": (ZEROS * 3, (20,), ZEROS),
    "restart": ([["ha_down"]], (0, 60, 900, 4000), [["ha_up"]]),
    "crash": ([["ha_down", True]], (0, 60, 900, 4000), [["ha_up"]]),
    "power cut in the house": (
        [["power", False], ["ha_down", True]], (60, 900), [["ha_up"], ["zero_meters", 2], ["power", True]],
    ),
    "restart into no network": ([["ha_down", True]], (60, 900), [["ha_up"], ["net", False], ["wait", 200], ["net", True]]),
    "reload": ([["reload"]], (0, 5, 100), []),
    "part of the charger is silent": ([["graphql", False]], (60, 400, 900), [["graphql", True]]),
    "silent at the start": ([["graphql", False], ["ha_down"], ["ha_up"]], (100, 900), [["graphql", True], ["wait", 400]]),
    "a fault": ([["fault", 6]], (60, 600), [["fault", 0]]),
    "the car's sensor is lost": ([["car_sensor", False]], (200, 1500), [["car_sensor", True]]),
    "off since the start": ([["power", False], ["ha_down"], ["ha_up"]], (320, 1200), [["power", True]]),
    "restart into no power": ([["ha_down"]], (20, 900), [["power", False], ["ha_up"], ["wait", 200], ["power", True]]),
    "firmware page silent at the start": (
        [["ha_down"], ["init_silent", True], ["ha_up"]], (100, 400), [["init_silent", False], ["wait", 700]],
    ),
    "commands get no reply": ([["lose_replies", 3]], (1, 5), [["look"], ["lose_replies", 0]]),
    "commands do nothing": ([["ignore_writes", 50]], (60, 300), [["ignore_writes", 0]]),
    "commands do nothing, then silence": (
        [["ignore_writes", 50]], (60, 300), [["graphql", False], ["wait", 300], ["graphql", True], ["ignore_writes", 0]],
    ),
    "no schedules and tariffs": ([["check"], ["settings", False]], (400, 4500), [["check"], ["settings", True]]),
    "impossible hours": ([["damage", "hours"]], (100, 600), [["damage", None]]),
    "slow replies": ([["latency", 1.5], ["slow_reads", 3.0]], (20, 200), [["latency", 0.1], ["slow_reads", 0]]),
}
# What happens. The first word says who does it: "ha" needs Home Assistant.
EVENTS: dict[str, list] = {
    "nothing": [],
    "another car": [["unplug"], ["wait", 60], ["plug", 30]],
    "another car at once": [["unplug"], ["plug", 55]],
    "the car leaves": [["unplug"]],
    "Home Assistant freezes": [["freeze", 40]],
    "the server's clock goes forward": [["clock", 65]],
    "the server's clock goes far forward": [["clock", 400]],
    "a car comes": [["unplug"], ["wait", 100], ["plug", 50]],
    "stopped at the charger": [["app", "stop", True]],
    "resumed at the charger": [["app", "stop", False]],
    "one charge at the charger": [["app", "one", True]],
    "one charge ended at the charger": [["app", "one", False]],
    "current at the charger": [["app", "current", 10]],
    "schedule at the charger": [["app", "schedule", [60, 480]]],
    "stop": [["ha", "stop_charging", True]],
    "resume": [["ha", "stop_charging", False]],
    "stop, resume": [["ha", "stop_charging", True], ["ha", "stop_charging", False]],
    "one charge": [["ha", "one_charge", True]],
    "one charge off": [["ha", "one_charge", False]],
    "current": [["ha", "charging_current", 10]],
    "a limit is typed": [["ha", "limit_energy", 7]],
    "a limit is switched on": [["ha", "limit_energy", 9], ["ha", "limit_energy_enabled", True]],
    "a limit is changed, off and on": [
        ["ha", "limit_energy", 7], ["wait", 3], ["ha", "limit_energy_enabled", False], ["ha", "limit_energy_enabled", True],
    ],
    "one charge, stop, one charge off": [
        ["ha", "one_charge", True], ["wait", 100], ["ha", "stop_charging", True], ["wait", 3], ["ha", "one_charge", False],
    ],
    "one charge ended at the charger, stop, resume": [
        ["ha", "one_charge", True], ["wait", 100], ["app", "one", False], ["ha", "stop_charging", True], ["wait", 100],
        ["ha", "stop_charging", False],
    ],
    "a schedule at the charger, then many orders": [
        ["app", "schedule", [60, 480]],
        *[["ha", "stop_charging", True], ["wait", 100], ["ha", "stop_charging", False], ["wait", 100]] * 4, ["check"],
    ],
    "a limit is switched off": [["ha", "limit_energy_enabled", False], ["ha", "limit_energy", 10]],
    "a higher target": [["ha", "target_soc", 90]],
    "a lower target": [["ha", "target_soc", 60]],
    "SOC limit off and on": [["ha", "limit_soc_enabled", False], ["ha", "limit_soc_enabled", True]],
    "all limits off and on": [["ha", "limit_disable_all", True], ["ha", "limit_disable_all", False],
                              ["ha", "limit_soc_enabled", True]],
    "all limits off": [["ha", "limit_disable_all", True]],
    "the level is typed in": [["type_soc", 6]],
    "a counter is reset": [["ha", "reset_counter_a"]],
    "a level typed, then a car": [["unplug"], ["wait", 100], ["ha", "initial_soc", 55], ["plug", 30]],
    "many orders at once": [
        ["latency", 0.8], ["together", [["charging_current", 10], ["one_charge", True], ["stop_charging", True]]],
        ["latency", 0.1],
    ],
    "a limit moved a little": [["before_poll"], ["ha", "limit_energy", 20.4]],
    "an order cut by a reload": [
        ["latency", 0.9], ["midway", [["charging_current", 10], ["schedule_1_enabled", True]]], ["latency", 0.1],
    ],
    "a schedule cut by a reload": [
        ["latency", 0.9], ["midway", [["schedule_1_enabled", True]]], ["latency", 0.1],
    ],
    "adaptive limit at the charger": [["app", "adaptive_current", 9]],
    "stopped and resumed at the charger": [["app", "stop", True], ["wait", 60], ["app", "stop", False]],
    "durations in hours": [["show_in_hours"]],
}
SCENES = 6


def scene_life(number: int, family: str) -> dict[str, Any]:
    """Six scenes in a row, each one more pair of a trouble and an event."""
    rng = random.Random(f"scene-{family}-{number}")
    pairs = [(trouble, event) for trouble in TROUBLES for event in EVENTS]
    random.Random(family).shuffle(pairs)
    steps: list[list[Any]] = [["ha", "limit_soc_enabled", True]]
    for index in range(number * SCENES, (number + 1) * SCENES):
        trouble, event = pairs[index % len(pairs)]
        begin, lasts, end = TROUBLES[trouble]
        happens = EVENTS[event]
        # Home Assistant takes no orders while it is down, only just before.
        ordered = any(step[0] in ("ha", "type_soc", "together", "midway") for step in happens)
        away = any(step[0] in ("ha_down", "net", "power") for step in begin)
        when = "before" if ordered and away else rng.choice(["before", "during", "during", "during", "after"])
        last = rng.choice(lasts)
        if rng.random() < 0.25:
            # Troubles seldom come alone.
            more, _lasts, over = TROUBLES[rng.choice(list(TROUBLES))]
            begin, end = [*begin, *more], [*over, *end]
        steps += STATES[rng.choice(list(STATES))]
        steps += [["check"]] * rng.randint(0, 1)
        steps += happens if when == "before" else []
        steps += begin
        steps += [["wait", round(last * 0.3)], *happens, ["wait", round(last * 0.7)]] if when == "during" else [["wait", last]]
        steps += end
        steps += happens if when == "after" else []
        steps += [["wait", rng.choice([5, 100, 600, 1800])], ["check"], ["unplug"], ["wait", 100], ["check"]]
        # Back to how every scene begins.
        steps += [["car_sensor", True], ["app", "schedule", None], ["app", "adaptive", 0], ["app", "adaptive_current", 7], ["app", "stop", False], ["app", "current", 16],
                  ["ha", "limit_disable_all", False], ["ha", "limit_soc_enabled", True], ["ha", "target_soc", 80],
                  ["wait", 100]]
    if family == "legacy":
        steps = [step for step in steps if "limit_energy_enabled" not in step and "limit_disable_all" not in step]
    if family != "reve":
        steps = [step for step in steps if step[0] not in ("graphql", "settings")]
    if family != "classic":
        steps = [step for step in steps if step != ["damage", "hours"]]
    plan = {"family": family, "car": rng.choices(["live", "rare", "none"], [7, 2, 1])[0], "steps": steps}
    if version := rng.choice(VERSIONS[family]):
        plan["version"] = version
    if rng.random() < 0.4:
        plan["capacity"] = 12.0
    if family != "legacy" and rng.random() < 0.4:
        plan["pauses"] = True
    return plan


def random_life(seed: int, family: str) -> dict[str, Any]:
    """Every second life is written by chance, the others go through the scenes."""
    if seed % 2:
        return scene_life(seed // 2, family)
    return Author(seed, family).write()


# What can happen in the middle of anything.
MISHAPS = (
    [["reload"]], [["ha_down"], ["wait", 30], ["ha_up"]], [["ha_down", True], ["ha_up"]],
    [["net", False], ["wait", 100], ["net", True]], [["net", False], ["wait", 700], ["net", True]],
    [["power", False], ["wait", 60], ["power", True]], [["unplug"], ["plug", 55]],
    [["before_poll"]], [["mid_poll"]], [["miss_a_poll"]], [["app", "stop", True]], [["app", "stop", False]],
    [["car_details"]],
)


def remixed_life(seed: int, family: str) -> dict[str, Any]:
    """Two past bugs in one life, with other waits and mishaps in between.

    Defects gather where defects were. These lives know where that is, so they
    are no part of the score.
    """
    rng = random.Random(f"remix-{family}-{seed}")
    bugs = json.loads(Path(__file__).with_name("known_bugs.json").read_text(encoding="utf-8"))
    lives = [bug["life"] for bug in bugs if bug.get("life", {}).get("family") == family]
    first, second = rng.choice(lives), rng.choice(lives)
    steps = [*first["steps"], ["check"], ["unplug"], ["wait", 100], *second["steps"], ["wait", 200], ["check"]]
    for _ in range(rng.randint(1, 3)):
        place = rng.randrange(len(steps))
        steps[place:place] = rng.choice(MISHAPS)
    varied = [
        ["wait", round(step[1] * rng.choice([0.3, 0.8, 1, 1.2, 2]), 1)] if step[0] == "wait" else step
        for step in steps
    ]
    return {**first, "steps": varied}
