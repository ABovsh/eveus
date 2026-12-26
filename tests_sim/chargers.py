"""Chargers that keep their own truth and answer like the real firmware.

Each family is checked against replies recorded from real chargers
(``recordings/``, ``test_recordings.py``). Change a rule here only with a
recording or a field report that shows it: a wrong belief copied into both the
simulator and the integration would hide a real defect.
"""

from __future__ import annotations

import asyncio
import copy
import json
import random
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl

import aiohttp

from .world import HOST, Clock

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
BASE_RATE = 4.32
STEP = 10.0
# A charge shorter than one poll can pass unseen.
BLINK = 90
STANDBY, CONNECTED, CHARGING, COMPLETE, PAUSED, ERROR = 2, 3, 4, 5, 6, 7
READS = ("/main", "/init")


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def clock_text(minute: float) -> str:
    return f"{int(minute) // 60:02}:{int(minute) % 60:02}:00"


def in_window(minute: float, start: float, stop: float) -> bool:
    if start < stop:
        return start <= minute < stop
    return minute >= start or minute < stop


class Reply:
    """The parts of an aiohttp response the integration reads."""

    def __init__(self, status: int, body: Any) -> None:
        self.status, self.headers = status, {}
        self.charset, self.content_type = "utf-8", "application/json"
        self._body = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.content_length = len(self._body)
        self.content = self

    async def read(self, _limit: int = -1) -> bytes:
        body, self._body = self._body, b""
        return body

    async def iter_chunked(self, _size: int):
        yield self._body

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                SimpleNamespace(real_url="http://charger"), (), status=self.status
            )


class _Request:
    def __init__(self, charger: Charger, url: str, options: dict) -> None:
        self._charger, self._url, self._options = charger, url, options

    async def __aenter__(self) -> Reply:
        return await self._charger.serve(self._url, self._options)

    async def __aexit__(self, *_exc) -> None:
        return None


class Charger:
    """Physics and HTTP faults shared by every family. Power in kW, energy in kWh."""

    family = "classic"
    zone = 2
    # 1.33 ignores a Stop from outside, so nobody can ask it for one.
    obeys_stop = True

    def __init__(self, clock: Clock, *, capacity: float = 50.0, pauses: bool = False) -> None:
        self.clock, self.capacity = clock, capacity
        # The state of a stopped charge is recorded only as complete (5); the
        # integration knows 6, paused, too, so some lives use that.
        self.pauses = pauses
        self._ticked = clock.monotonic()
        self.random = random.Random(0)
        self.soc = 40.0
        self.plugged = self.stop = self.one = False
        self.car_ready = True
        self.fault = 0
        self.current = 16
        self.volts = 230.0
        # The first slot opens and closes charging, the second sets a tariff.
        self.schedule: tuple[int, int] | None = None
        # Start, stop, price and, on REVE, which of its four rows holds it.
        self.night_rate: tuple | None = None
        self.adaptive, self.adaptive_current = 0, 7
        self.energy = self.cost = self.seconds = 0.0
        self.spent = 0.0
        # The session clock when charging last ended; the clock itself runs on.
        self.charged_until = self._charging_since = 0.0
        self.blinked = False
        self.total, self.meters = 5000.0, [100.0, 200.0]
        # What the session meter has counted in all sessions.
        self.counted = 0.0
        self.meter_costs = [400.0, 800.0]
        self.sessions: list[dict[str, float]] = []
        self.transitions: list[tuple[float, int, int]] = []
        # When each charge ended, and the energy of the session by then.
        self.finishes: list[tuple[float, float]] = []
        self._last_state = STANDBY
        self.writes: list[tuple[float, str, Any]] = []
        self.requests: list[tuple[float, str]] = []
        # Faults on the way to Home Assistant.
        self.power = self.net = True
        self.latency = 0.1
        # How much longer a full status takes to arrive than a short yes.
        self.read_delay = 0.0
        # The page that names the firmware can fail while the status answers.
        self.init_silent = False
        self.lost_replies = self.ignored_writes = self.missed_reads = 0
        self.took_no_notice = False
        self.damage: tuple[str, float] | None = None
        self.zero_meters = 0

    # How much more the lifetime meter and counter B count than the session does.
    total_runs_ahead = 0.0

    # -- physics

    @property
    def minute(self) -> float:
        return (self.clock.time() + self.zone * 3600) % 86400 / 60

    @property
    def window_open(self) -> bool:
        return self.schedule is None or in_window(self.minute, *self.schedule[:2])

    @property
    def rate(self) -> float:
        if self.night_rate and in_window(self.minute, *self.night_rate[:2]):
            return self.night_rate[2]
        return BASE_RATE

    @property
    def kilowatts(self) -> float:
        return self.current * self.volts / 1000

    @property
    def meters_apart(self) -> float:
        """How far the lifetime meter has run ahead of the session meter."""
        return self.total - 5000.0 - self.counted

    @property
    def full(self) -> bool:
        return self.soc >= 100 - 1e-9

    def permitted(self) -> bool:
        return self.window_open or self.one

    @property
    def charging(self) -> bool:
        return (
            self.power and self.plugged and self.car_ready and not self.fault
            and not self.stop and not self.full and self.permitted()
        )

    @property
    def state(self) -> int:
        if self.fault:
            return ERROR
        if not self.plugged:
            return STANDBY
        if self.charging:
            return CHARGING
        if self.stop and self.pauses and self.energy > 0:
            return PAUSED
        return COMPLETE if self.energy > 0 else CONNECTED

    def tick(self) -> None:
        now = self.clock.monotonic()
        while self._ticked < now - 1e-9:
            step = min(now - self._ticked, STEP)
            self._advance(step, now - self._ticked - step)
            self._ticked += step
        self._note_state()

    def _advance(self, step: float, behind: float) -> None:
        """One step of physics, at the time it happened."""
        if not self.power:
            return
        self.clock.offset -= behind
        try:
            if self.plugged:
                self.seconds += step
            if self.charging:
                energy = min(self.kilowatts * step / 3600, (100 - self.soc) * self.capacity / 100)
                money = energy * self.rate
                self.energy += energy
                self.cost += money
                self.spent += money
                self.counted += energy
                more = energy * (1 + self.total_runs_ahead)
                self.total += more
                self.meters = [self.meters[0] + energy, self.meters[1] + more]
                self.meter_costs = [value + money for value in self.meter_costs]
                self.soc += energy / self.capacity * 100
            self._note_state()
        finally:
            self.clock.offset += behind

    def _note_state(self) -> None:
        state = self.state
        if state != self._last_state:
            now = self.clock.monotonic()
            if state == CHARGING:
                self._charging_since = now
            elif self._last_state == CHARGING:
                # An unplugged REVE has already forgotten the session.
                ended = self.sessions[-1] if not self.plugged else {"energy": self.energy}
                self.finishes.append((now, ended["energy"]))
                if now - self._charging_since > BLINK:
                    self.charged_until = self.seconds
                else:
                    self.blinked = True
            self.transitions.append((self.clock.monotonic(), self._last_state, state))
            self._last_state = state

    # -- the car, the person at the charger and the mains

    def plug(self, soc: float) -> None:
        if not self.plugged:
            self.tick()
            self.soc, self.plugged = soc, True
            self.new_session()
            self._note_state()

    def unplug(self) -> None:
        if self.plugged:
            self.tick()
            if self.charging:
                if self.clock.monotonic() - self._charging_since > BLINK:
                    self.charged_until = self.seconds
                else:
                    self.blinked = True
            self.sessions.append(
                {
                    "energy": self.energy, "cost": self.cost, "seconds": self.charged_until,
                    "blinked": self.blinked,
                }
            )
            self.plugged = False
            self.on_unplug()
            self._note_state()

    def new_session(self) -> None:
        self.blinked = False
        self.energy = self.cost = self.seconds = self.charged_until = 0.0

    def on_unplug(self) -> None:
        self.one = False

    def app_command(self, name: str, value: Any) -> None:
        """A setting changed in the charger's own app or on its screen."""
        self.tick()
        setattr(self, name, value)
        self._note_state()

    def power_off(self) -> None:
        self.tick()
        self.power = False

    def power_on(self) -> None:
        self.tick()
        if not self.power:
            self.power = True
            if self.plugged:
                self.new_session()
            self.on_boot()
            self._note_state()

    def on_boot(self) -> None:
        self.one = False

    # -- HTTP

    def post(self, url: str, **options) -> _Request:
        return _Request(self, url, options)

    get = post

    def is_write(self, path: str, _data: Any) -> bool:
        return path not in READS

    async def serve(self, url: str, options: dict) -> Reply:
        path = "/" + url.split(HOST, 1)[1].lstrip("/")
        limit = getattr(options.get("timeout"), "total", None) or 10
        self.requests.append((self.clock.monotonic(), path))
        await asyncio.sleep(self.latency / 2)
        if not (self.power and self.net):
            await self._silence(limit)
        self.tick()
        data = options.get("data")
        write = self.is_write(path, data)
        if self.init_silent and path == "/init":
            await self._silence(limit)
        if self.missed_reads and not write:
            self.missed_reads -= 1
            await self._silence(limit)
        if self.damage and not write and self.random.random() < self.damage[1]:
            return await self._damaged(path, data, options.get("headers") or {}, limit)
        if write and self.ignored_writes:
            self.ignored_writes -= 1
            self.took_no_notice = True
            return self.ignore(path)
        reply = self.answer(path, data, options.get("headers") or {})
        self._note_state()
        if write and self.lost_replies:
            self.lost_replies -= 1
            await self._silence(limit)
        await asyncio.sleep(self.latency / 2 + (0.0 if write else self.read_delay))
        if not (self.power and self.net):
            await self._silence(limit)
        return reply

    async def _silence(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        raise TimeoutError

    def ignore(self, _path: str) -> Reply:
        """Say yes and do nothing."""
        return Reply(200, "ok")

    async def _damaged(self, path: str, data: Any, headers: dict, limit: float) -> Reply:
        kind = self.damage[0]
        if kind == "absurd":
            # A well-formed reply with impossible session numbers.
            true = self.energy, self.cost
            self.energy, self.cost = -5.0, 1e12
            try:
                return self.answer(path, data, headers)
            finally:
                self.energy, self.cost = true
        if kind == "hours":
            # Never seen, but nothing in the firmware rules it out.
            hours = {"sh1Enabled": 1, "sh1Start": -60, "sh1Stop": 480}
            if path == "/main" and self.family == "classic":
                return Reply(200, {**self.reply(), **hours})
            return self.answer(path, data, headers)
        if kind == "timeout":
            await self._silence(limit)
        await asyncio.sleep(self.latency)
        return {
            "error": Reply(500, "error"),
            "garbage": Reply(200, "\x00\x7f{{"),
            "cut": Reply(200, '{"state":4,"currentSet":16,"ses'),
            "partial": Reply(200, {"currentSet": self.current}),
            "page": Reply(200, "<html>login</html>"),
        }[kind]

    def reported_meters(self) -> tuple[float, list[float], list[float]]:
        """Totals as the reply gives them; right after a boot they can read zero."""
        if self.zero_meters:
            self.zero_meters -= 1
            return 0.0, [0.0, 0.0], [0.0, 0.0]
        return self.total, self.meters, self.meter_costs

    def reset_meter(self, index: int) -> None:
        self.meters[index] = self.meter_costs[index] = 0.0

    def answer(self, path: str, data: Any, headers: dict) -> Reply:
        raise NotImplementedError

    def controls(self) -> dict[str, Any]:
        """The settings on the charger that a Home Assistant control shows."""
        raise NotImplementedError

    def readings(self) -> dict[str, float]:
        """What the charger measures or knows, in the units Home Assistant shows."""
        return {
            "current": self.current if self.charging else 0,
            "power": self.kilowatts * 1000 if self.charging else 0,
            "current_set": self.current, "voltage": self.volts,
            "primary_rate_cost": BASE_RATE, "active_rate_cost": self.rate,
            "adaptive_current_limit": self.adaptive_current,
        }


class Classic(Charger):
    """R3 firmware: flags in ``/main``, one setting per ``/pageEvent`` write."""

    # Recorded on R3.05.4: a read 0.15 s after a write still shows the old value,
    # one 1.16 s after it the new one.
    readback_delay = 1.0

    def __init__(self, clock: Clock, **options) -> None:
        super().__init__(clock, **options)
        self.main = self.first_reply()
        self.volts = float(self.main.get("voltMeas1") or 230)
        self._pending: list[tuple[float, str, Any]] = []

    def first_reply(self) -> dict[str, Any]:
        reply = fixture("real_main_response.json")
        reply.update(
            sh1Enabled=0, sh2Enabled=0, evseEnabled=0, vBat=3.0, timeZone=self.zone,
            tarifAEnable=0, tarifBEnable=0, aiStatus=0, energyLimit=20, timeLimit=7200,
            leakValue=34, leakValueH=34,
        )
        return reply

    @property
    def limit(self) -> int:
        """The subState of the session limit that is reached, or 0."""
        if self.main.get("suspendLimits"):
            return 0
        if self.main.get("energyLimitS") and self.energy >= self.main["energyLimit"]:
            return 2
        if self.main.get("timeLimitS") and self.seconds >= self.main["timeLimit"]:
            return 3
        return 0

    def permitted(self) -> bool:
        return super().permitted() and not self.limit

    @property
    def substate(self) -> int:
        if self.fault:
            return self.fault
        if self.stop:
            return 1
        if self.limit:
            return self.limit
        return 0 if self.permitted() else 5

    def flags(self) -> dict[str, Any]:
        flags = {
            "evseEnabled": int(self.stop), "oneCharge": int(self.one), "aiStatus": self.adaptive,
            "aiModecurrent": self.adaptive_current,
        }
        if self.schedule:
            flags.update(sh1Enabled=1, sh1Start=self.schedule[0], sh1Stop=self.schedule[1])
        else:
            flags["sh1Enabled"] = 0
        if self.night_rate:
            start, stop, price = self.night_rate[:3]
            flags.update(
                tarifAEnable=1, tarifAStart=start, tarifAStop=stop, tarifAValue=round(price * 100),
                activeTarif=int(in_window(self.minute, start, stop)),
            )
        else:
            flags.update(tarifAEnable=0, activeTarif=0)
        flags["currentSet"] = self.current
        return flags

    def reply(self) -> dict[str, Any]:
        charging = self.charging
        total, meters, costs = self.reported_meters()
        reply = {
            **self.main, **self.flags(),
            "state": self.state, "subState": self.substate,
            "pilot": 2 if charging else int(self.plugged), "sessionStarted": int(charging),
            "sessionTime": int(self.seconds), "sessionEnergy": round(self.energy, 3),
            "sessionMoney": round(self.cost, 3), "totalEnergy": round(total, 3),
            "IEM1": round(meters[0], 3), "IEM2": round(meters[1], 3),
            "IEM1_money": round(costs[0], 3), "IEM2_money": round(costs[1], 3),
            "powerMeas": self.kilowatts * 1000 if charging else 0,
            "curMeas1": self.current if charging else 0,
            "systemTime": int(self.clock.time() + self.zone * 3600),
        }
        now = self.clock.monotonic()
        self._pending = [item for item in self._pending if item[0] > now]
        for _until, key, old in reversed(self._pending):
            reply[key] = old
        return reply

    def answer(self, path: str, data: Any, headers: dict) -> Reply:
        if path == "/main":
            return Reply(200, self.reply())
        if path == "/pageEvent":
            form = dict(parse_qsl(data))
            self.write(form["pageevent"], form[form["pageevent"]])
            return Reply(200, "ok")
        return Reply(404, "")

    def write(self, key: str, text: str) -> None:
        number = float(text)
        value = int(number) if number == int(number) else number
        self.writes.append((self.clock.monotonic(), key, value))
        before = {**self.main, **self.flags()}.get(key)
        self.apply(key, value)
        if before is not None and self.readback_delay:
            self._pending.append((self.clock.monotonic() + self.readback_delay, key, before))

    def apply(self, key: str, value: Any) -> None:
        schedule = {"sh1Start": 0, "sh1Stop": 1}
        if key == "evseEnabled":
            self.stop = bool(value)
        elif key == "oneCharge":
            self.one = bool(value)
        elif key == "currentSet":
            self.current = value
        elif key == "aiMode":
            self.adaptive = value
        elif key == "energyLimit":
            self.main[key] = value / 1000
        elif key == "suspendLimits":
            self.main[key] = value
            if value:
                self.main.update(energyLimitS=0, timeLimitS=0, moneyLimitS=0)
        elif key in ("rstEM1", "rstEM2"):
            self.reset_meter(int(key[-1]) - 1)
        elif key == "sh1Enabled":
            self.schedule = (self.main["sh1Start"], self.main["sh1Stop"]) if value else None
        elif key in schedule:
            self.main[key] = value
            if self.schedule:
                self.schedule = (self.main["sh1Start"], self.main["sh1Stop"])
        elif key in self.main:
            self.main[key] = value

    def app_command(self, name: str, value: Any) -> None:
        super().app_command(name, value)
        if name == "schedule" and value:
            self.main.update(sh1Start=value[0], sh1Stop=value[1])

    def controls(self) -> dict[str, Any]:
        return {
            "stop_charging": self.stop, "one_charge": self.one,
            "charging_current": self.current, "schedule_1_enabled": self.schedule is not None,
            "limit_energy_enabled": bool(self.main["energyLimitS"]),
            "limit_energy": self.main["energyLimit"],
            "limit_time_enabled": bool(self.main["timeLimitS"]),
            "limit_time": self.main["timeLimit"] / 60,
            "limit_disable_all": bool(self.main["suspendLimits"]),
            "ground_protection": self.main["groundCtrl"] == 1,
            "schedule_1_start": clock_text(self.main["sh1Start"]),
        }

    def readings(self) -> dict[str, float]:
        return {**super().readings(), "leakage_current": 0.34}


class Legacy(Classic):
    """1.x firmware: its own state codes, a flag word, settings named in a header."""

    family = "legacy"
    readback_delay = 0.0
    # 4 is a pilot fault here and Charging on newer firmware.
    CODES = {STANDBY: 1, CONNECTED: 2, CHARGING: 3, COMPLETE: 2, ERROR: 4}
    STOP_BIT, SCHEDULE_BIT = 1 << 9, 1 << 3

    def __init__(self, clock: Clock, *, version: str = "1.51", **options) -> None:
        # 1.33 has no flag keys, only the word, and cannot tell a car during a Stop.
        self.word_only = version == "1.33"
        self.obeys_stop = not self.word_only
        # Recorded: the lifetime meter took 1.221 kWh while the session took 1.070.
        self.total_runs_ahead = 0.14 if self.word_only else 0.0
        super().__init__(clock, **options)

    def first_reply(self) -> dict[str, Any]:
        reply = fixture(
            "fw133_charging_main.json" if self.word_only else "fw151_unknown_state_main.json"
        )
        reply.update(limitsStatus=0, timeZone=self.zone, tarif_2_status=0, current_tarif=0)
        return reply

    @property
    def limit(self) -> int:
        return 0

    @property
    def pilot(self) -> int:
        if self.word_only and self.stop:
            return 4
        if not self.plugged:
            return 1
        return 3 if self.charging else 2

    def reply(self) -> dict[str, Any]:
        full = super().reply()
        reply = {key: full[key] for key in self.main if key in full}
        reply.update(
            state=20 if self.stop else self.CODES[self.state], pilot=self.pilot,
            limitsStatus=self.STOP_BIT if self.stop else 0,
        )
        if self.word_only:
            reply["evseEnabled"] = 1
        return reply

    def answer(self, path: str, data: Any, headers: dict) -> Reply:
        if path == "/init":
            reply = fixture("fw151_init.json")
            if self.word_only:
                reply["ESP_SW_version"] = 133
            return Reply(200, reply)
        if path == "/pageEvent":
            key = headers.get("pageEvent")
            form = dict(parse_qsl(data))
            if key not in form:
                return Reply(400, "")
            self.write(key, form[key])
            return Reply(200, "ok")
        return super().answer(path, data, headers)

    def apply(self, key: str, value: Any) -> None:
        if key == "limitsStatus":
            self.set_stop(bool(int(value) & self.STOP_BIT))
        elif key == "energyLimit":
            self.main[key] = value
        elif key != "evseEnabled" or not self.word_only:
            super().apply(key, value)

    def set_stop(self, stop: bool) -> None:
        # Recorded on 1.33: the session starts over when a Stop is released.
        released, self.stop = self.stop and not stop, stop
        if released and self.word_only and self.plugged:
            self.new_session()

    def app_command(self, name: str, value: Any) -> None:
        if name != "stop":
            super().app_command(name, value)
            return
        self.tick()
        self.set_stop(value)
        self._note_state()

    def controls(self) -> dict[str, Any]:
        # The page shows Ground control on for 2 and off for 1.
        controls = {
            "stop_charging": self.stop, "charging_current": self.current,
            "ground_protection": self.main["groundCtrl"] == 2,
            "schedule_1_start": clock_text(self.main["startSchedule1"]),
        }
        if not self.word_only:
            controls["limit_energy"] = self.main["energyLimit"]
        return controls

    def readings(self) -> dict[str, float]:
        return Charger.readings(self)


class Reve(Charger):
    """REVE firmware: GraphQL, with ``/main`` as the older status page."""

    family = "reve"
    # Which of the app's schedule rows holds the window.
    row = 0

    def __init__(self, clock: Clock, *, version: str = "REVE_PLUS_1.0.5", **options) -> None:
        # One setting holds Stop (2), One Charge (0) and normal charging (1).
        self.command, self.manual, self.graphql = 1, False, True
        # The long answer with schedules and tariffs can fail by itself.
        self.settings = True
        self.plugged = self.started = False
        self.has_manual_control = version >= "REVE_PLUS_1.0.3"
        self.limits: dict[str, Any] = dict.fromkeys(("energyLimit", "timeLimit", "costLimit"))
        super().__init__(clock, **options)
        self.volts = 227.0
        self.main = fixture("reve_main_response.json")
        self.main.update(verFWWifi=version, timeZone=self.zone)
        self.station = fixture("reve_graphql_station.json")["data"]["stationData"]
        extras = fixture("reve_graphql_extras.json")["data"]["stationData"]
        self.station.update(
            wifiFWVersion=version, scheduleV2=extras["scheduleV2"], ratesV2=extras["ratesV2"]
        )
        # People add a third one in the app.
        self.station["scheduleV2"].append({**self.station["scheduleV2"][1], "name": "Schedule 3"})
        self.station["ratesV2"]["base"] = BASE_RATE
        self.station["timeSettings"]["timeZone"] = self.zone
        self.command, self.manual = 1, False
        self.records: list[dict[str, int]] = []

    @property
    def stop(self) -> bool:
        return self.command == 2

    @stop.setter
    def stop(self, value: bool) -> None:
        self._command(2 if value else 1)

    @property
    def one(self) -> bool:
        return self.command == 0

    @one.setter
    def one(self, value: bool) -> None:
        self._command(0 if value else 1)

    def _command(self, command: int) -> None:
        self.command = command
        # Newer versions report manual mode even when no car is plugged in.
        if command != 1 and (self.plugged or self.has_manual_control):
            self.manual = True

    @property
    def limit(self) -> bool:
        limits = self.limits
        return bool(
            (limits["energyLimit"] and self.energy * 1000 >= limits["energyLimit"])
            or (limits["timeLimit"] and self.seconds >= limits["timeLimit"])
            or (limits["costLimit"] and self.cost >= limits["costLimit"])
        )

    def permitted(self) -> bool:
        return self.manual or (self.window_open and not self.limit)

    @property
    def substate(self) -> int:
        if self.fault:
            return self.fault
        if self.stop or not self.permitted():
            return 9
        return 0

    def _note_state(self) -> None:
        super()._note_state()
        if self.charging and not self.started:
            # A limit written before the first start is accepted, then dropped.
            self.started = True
            self.limits = dict.fromkeys(self.limits)

    def plug(self, soc: float) -> None:
        super().plug(soc)
        # Not recorded: a Stop given before the car came. Taken as documented,
        # that any Stop means manual mode while a car is there.
        self.manual = self.manual or self.command != 1

    def on_unplug(self) -> None:
        """The unplug clears Stop, One Charge, manual mode and the limits."""
        self.command, self.manual, self.started = 1, False, False
        self.limits = dict.fromkeys(self.limits)
        number = len(self.records) % 20
        self.records.append(
            {
                "stopAt": int(self.clock.time()), "minVoltageA": 210 + number,
                "maxVoltageA": 231 + number, "maxRelayTemp": 30 + number,
            }
        )
        self.new_session()

    def on_boot(self) -> None:
        """A restart ends One Charge; the charge goes on only inside a window."""
        self.command, self.manual = 1, False
        self.started = False

    def ignore(self, path: str) -> Reply:
        if path == "/graphql":
            return Reply(200, {"data": {"updateStationData": {"success": True}}})
        return super().ignore(path)

    def _schedule(self) -> list[dict[str, Any]]:
        slots = copy.deepcopy(self.station["scheduleV2"])
        for slot in slots:
            slot["enabled"] = False
        if self.schedule:
            slots[self.row].update(enabled=True, start=self.schedule[0], end=self.schedule[1])
        return slots

    def _rates(self) -> dict[str, Any]:
        rates = copy.deepcopy(self.station["ratesV2"])
        if self.night_rate:
            start, stop, price, row = self.night_rate
            rates["rates"][row].update(enabled=True, start=start, end=stop, value=price)
        return rates

    def station_reply(self) -> dict[str, Any]:
        charging = self.charging
        total, meters, costs = self.reported_meters()
        reply = copy.deepcopy(self.station)
        reply.update(
            stationState=self.state, stationSubState=self.substate,
            pilotStatus=2 if charging else int(self.plugged), isSessionStarted=charging,
            chargingCommand=self.command, stationCurrent=self.current, totalEnergy=total,
            adaptiveModeStatus=self.adaptive,
            scheduleV2=self._schedule(), ratesV2=self._rates(),
            session={
                "sessionTime": int(self.seconds), "sessionEnergy": self.energy,
                "sessionCost": self.cost, **self.limits,
            },
            iem={
                "IEM1": meters[0], "IEM2": meters[1],
                "IEM1_money": costs[0], "IEM2_money": costs[1],
            },
        )
        reply["measurements"].update(
            powerMeasurement=self.kilowatts if charging else 0,
            curMeasurement1=self.current if charging else 0,
        )
        reply["timeSettings"]["systemTime"] = datetime.fromtimestamp(
            self.clock.time(), UTC
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        if self.has_manual_control:
            reply["chargingManualControl"] = self.manual
            reply["adaptiveModeCurrent"] = self.adaptive_current
        return reply

    def main_reply(self) -> dict[str, Any]:
        total, meters, costs = self.reported_meters()
        return {
            **self.main,
            "state": self.state, "subState": self.substate, "currentSet": self.current,
            "aiModecurrent": self.adaptive_current,
            "systemTime": int(self.clock.time() + self.zone * 3600), "totalEnergy": total,
            "IEM1": meters[0], "IEM2": meters[1],
            "IEM1_money": costs[0], "IEM2_money": costs[1],
            "powerMeas": self.kilowatts * 1000 if self.charging else 0,
            "energyLimitS": int(self.limits["energyLimit"] is not None),
            "timeLimitS": int(self.limits["timeLimit"] is not None),
            "moneyLimitS": int(self.limits["costLimit"] is not None),
            # Recorded only with every limit off, when all three read 0.
            "energyLimit": (self.limits["energyLimit"] or 0) / 1000,
            "timeLimit": self.limits["timeLimit"] or 0,
            "moneyLimit": self.limits["costLimit"] or 0,
        }

    def is_write(self, path: str, data: Any) -> bool:
        if path == "/graphql":
            return json.loads(data)["query"].lstrip().startswith("mutation")
        return super().is_write(path, data)

    def answer(self, path: str, data: Any, headers: dict) -> Reply:
        if path == "/main":
            return Reply(200, self.main_reply())
        if path != "/graphql":
            return Reply(404, "")
        if not self.graphql:
            return Reply(500, "error")
        body = json.loads(data)
        if "listSessions" in body["query"]:
            page = {"totalCount": len(self.records), "items": self.records[-1:]}
            return Reply(200, {"data": {"listSessions": page}})
        if self.is_write(path, data):
            accepted = all([self.write(*item) for item in body["variables"]["input"].items()])
            return Reply(200, {"data": {"updateStationData": {"success": accepted}}})
        if not self.settings and "scheduleV2" in body["query"]:
            return Reply(500, "error")
        reply = self.station_reply()
        asked = {key: value for key, value in reply.items() if key in body["query"]}
        return Reply(200, {"data": {"stationData": asked}})

    def write(self, key: str, value: Any) -> bool:
        self.writes.append((self.clock.monotonic(), key, value))
        if key == "chargingCommand":
            self._command(value)
        elif key == "chargingManualControl":
            self.manual = bool(value)
        elif key == "stationCurrent":
            self.current = value
        elif key == "adaptiveModeStatus":
            self.adaptive = value
        elif key == "session":
            self.limits.update(value)
            return None not in value.values()
        elif key == "timeSettings":
            self.station[key].update(value)
        elif key == "iem":
            self.reset_meter(int(next(iter(value))[-1]) - 1)
        elif key == "scheduleV2":
            slots = self.station[key] = copy.deepcopy(value)
            enabled = [row for row, slot in enumerate(slots) if slot["enabled"]]
            self.row = enabled[0] if enabled else 0
            slot = slots[self.row]
            self.schedule = (slot["start"], slot["end"]) if enabled else None
        else:
            self.station[key] = value
        return True

    def app_command(self, name: str, value: Any) -> None:
        if name == "schedule" and value:
            self.row = value[2] if len(value) > 2 else 0
            self.station["scheduleV2"][self.row].update(start=value[0], end=value[1])
        super().app_command(name, value)

    def controls(self) -> dict[str, Any]:
        controls = {
            "stop_charging": self.stop, "charging_current": self.current,
            "schedule_1_enabled": self.schedule is not None and self.row == 0,
            "schedule_1_start": clock_text(self.station["scheduleV2"][0]["start"]),
            "limit_energy_enabled": self.limits["energyLimit"] is not None,
            "limit_time_enabled": self.limits["timeLimit"] is not None,
        }
        if self.limits["energyLimit"] is not None:
            controls["limit_energy"] = self.limits["energyLimit"] / 1000
        if not self.stop:
            # One Charge asked for during a Stop waits in Home Assistant.
            controls["one_charge"] = self.one
        if self.plugged:
            controls["manual_mode"] = self.manual
        return controls


FAMILIES = {"classic": Classic, "legacy": Legacy, "reve": Reve}
