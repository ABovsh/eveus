"""Random lives. The same seed gives the same life on every version."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

VERSIONS = {
    "classic": [None],
    "legacy": ["1.51", "1.33"],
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
        # A 1.33 charger is known to ignore commands, a REVE one is not.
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


def random_life(seed: int, family: str) -> dict[str, Any]:
    return Author(seed, family).write()


# What can happen in the middle of anything.
MISHAPS = (
    [["reload"]], [["ha_down"], ["wait", 30], ["ha_up"]], [["ha_down", True], ["ha_up"]],
    [["net", False], ["wait", 100], ["net", True]], [["net", False], ["wait", 700], ["net", True]],
    [["power", False], ["wait", 60], ["power", True]], [["unplug"], ["plug", 55]],
    [["before_poll"]], [["mid_poll"]], [["miss_a_poll"]], [["app", "stop", True]], [["app", "stop", False]],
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
