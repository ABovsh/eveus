"""Hold a lifetime meter that drops for a single poll.

A charger that is still starting reports its lifetime meters as 0: REVE_PLUS
1.0.3 did on 2026-10-23, one poll with Total Energy, Counter A/B energy and
Counter B cost all at 0, then the real values again. A ``total_increasing``
sensor reads such a dip as a meter reset, so Home Assistant's statistics and
every utility meter built on it count the whole lifetime once more.

So a meter lower than its last accepted reading keeps that reading until the
drop repeats in ``METER_DROP_CONFIRM_POLLS`` polls in a row (a reset in the
charger's app, a replaced board), or until Home Assistant itself reset that
counter. Growth passes through.

A counter reset here just before the charger went out of reach can be back at its
old reading or past it when the charger answers again. The other counter then
tells: both count the same charge, so the one that grew less was reset in between.
It is shown at 0 for that one poll, or the statistics would take it for growth.

The last accepted readings are kept in storage (``METER_STORE_VERSION``): a
restart or reload of the entry begins without the guard's memory, usually with
the charger switched off, and the first poll after it comes up can be the zero
poll itself. The moment each meter was last reset is kept beside them: a cost
sensor names it as its ``last_reset``, and after a crash it must name the same
moment again, or the statistics count everything since the reset twice.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
import time
from datetime import datetime
from typing import Any, Final

from homeassistant.util import dt as dt_util

from .const import MAX_COST_VALUE, MAX_ENERGY_KWH, OFFLINE_UPDATE_INTERVAL

METER_DROP_CONFIRM_POLLS: Final = 3
# Allow a missed offline refresh and its next retry, with a hard expiry.
_RESET_CONFIRM_SECONDS: Final = 2 * OFFLINE_UPDATE_INTERVAL
# The two counters run together. They are rounded and read a moment apart.
_COUNTERS_APART_KWH: Final = 0.12
# Home Assistant takes a drop for a reset only below 0.9 of the last reading.
_PLAIN_DROP: Final = 0.8
METER_STORE_VERSION: Final = 1
# The readings are saved when they changed and this long has passed since the
# last save: a baseline a little behind is as good against a dip to zero.
METER_SAVE_INTERVAL_SECONDS: Final = 900


def meter_store_key(entry_id: str) -> str:
    """The entry-scoped storage key for the last accepted meter readings."""
    return f"eveus_meters_{entry_id}"


_METER_MAXIMUMS: Final = {
    "totalEnergy": MAX_ENERGY_KWH,
    "IEM1": MAX_ENERGY_KWH,
    "IEM2": MAX_ENERGY_KWH,
    "IEM1_money": MAX_COST_VALUE,
    "IEM2_money": MAX_COST_VALUE,
}
# The stored record's key for the moments of the resets.
RESET_AT: Final = "reset_at"
# Its key for the meters reset from Home Assistant and not read since.
AWAITED: Final = "awaited"
# The counter reset commands and the meters each one zeroes.
_RESETS: Final[dict[str, tuple[str, ...]]] = {
    "rstEM1": ("IEM1", "IEM1_money"),
    "rstEM2": ("IEM2", "IEM2_money"),
}

# The counter that counts the same charge as the one reset.
_TWIN: Final = {"IEM1": "IEM2", "IEM1_money": "IEM2", "IEM2": "IEM1", "IEM2_money": "IEM1"}
_COUNTER_OF: Final = {"IEM1_money": "IEM1", "IEM2_money": "IEM2"}


def _number(value: Any, maximum: int) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= maximum:
        return None
    return value


class MeterGuard:
    """Per charger: the last accepted value of each lifetime meter."""

    def __init__(self) -> None:
        self._accepted: dict[str, float] = {}
        self._drops: dict[str, int] = {}
        self._resets: dict[str, float] = {}
        self._stored: set[str] = set()
        self._zeroed: set[str] = set()
        self._reset_at: dict[str, datetime] = {}

    @property
    def stored(self) -> frozenset[str]:
        """The meters whose accepted reading still comes from storage."""
        return frozenset(self._stored)

    def baseline(self) -> dict[str, float]:
        """The last accepted reading of each meter seen so far."""
        return dict(self._accepted)

    def reset_at(self, key: str) -> datetime | None:
        """When the meter's last reset was accepted, if one was seen."""
        return self._reset_at.get(key)

    def record(self) -> dict[str, Any]:
        """What storage keeps: the readings, and the resets seen so far."""
        record: dict[str, Any] = self.baseline()
        if self._reset_at:
            record[RESET_AT] = {key: at.isoformat() for key, at in self._reset_at.items()}
        if self._resets:
            record[AWAITED] = sorted(self._resets)
        return record

    @contextmanager
    def stage(self) -> Iterator[MeterGuard]:
        """Keep the published readings until the poll can commit."""
        staged = MeterGuard()
        staged._accepted = self._accepted.copy()
        staged._drops = self._drops.copy()
        staged._stored = self._stored.copy()
        staged._reset_at = self._reset_at.copy()
        previous_resets = self._resets.copy()
        staged._resets = previous_resets.copy()
        yield staged

        self._accepted = staged._accepted
        self._drops = staged._drops
        self._stored = staged._stored
        self._zeroed = staged._zeroed
        self._reset_at = staged._reset_at
        # Keep commands acknowledged while the poll waited for storage.
        self._resets = staged._resets | {
            key: deadline for key, deadline in self._resets.items()
            if previous_resets.get(key) is not deadline
        }

    @property
    def held(self) -> frozenset[str]:
        """The meters not shown as the charger tells them now: a lower reading
        waits to be confirmed, or a reset nobody saw is shown as 0."""
        return frozenset(self._drops) | self._zeroed

    def seed(self, saved: Any) -> None:
        """Take the readings a previous run saved, for the meters not yet seen.

        They come back from disk: anything but a finite non-negative number
        under a known meter key is ignored.
        """
        if not isinstance(saved, Mapping):
            return
        for key, maximum in _METER_MAXIMUMS.items():
            value = _number(saved.get(key), maximum)
            if value is not None and key not in self._accepted:
                self._accepted[key] = value
                self._stored.add(key)
        resets = saved.get(RESET_AT)
        for key, stamp in resets.items() if isinstance(resets, Mapping) else ():
            at = dt_util.parse_datetime(stamp) if isinstance(stamp, str) else None
            if key in self._stored and at is not None and at.tzinfo is not None:
                self._reset_at[key] = at
        # The first reading tells whether the counter was reset, as after an outage.
        awaited = saved.get(AWAITED)
        now = time.monotonic()
        self._resets.update({
            key: now for key in (awaited if isinstance(awaited, list) else ())
            if isinstance(key, str) and key in _TWIN and key in self._stored
        })

    def forget_pending_drops(self) -> None:
        """A missed poll breaks the streak but keeps accepted readings and resets."""
        self._drops.clear()

    def expect_reset(self, command: str) -> bool:
        """Home Assistant just reset a counter: take its next drop at once.

        Returns whether the command was such a reset."""
        meters = _RESETS.get(command, ())
        deadline = time.monotonic() + _RESET_CONFIRM_SECONDS
        self._resets.update(dict.fromkeys(meters, deadline))
        return bool(meters)

    def _reset_unseen(
        self, key: str, payload: Mapping[str, Any], before: Mapping[str, float], awaited: set[str]
    ) -> bool:
        """Whether the counter grew less than its twin since the last reading,
        or than the lifetime meter when both were reset."""
        counter, twin = _COUNTER_OF.get(key, key), _TWIN[key]
        if twin in awaited:
            twin = "totalEnergy"
        now = [_number(payload.get(name), _METER_MAXIMUMS[name]) for name in (counter, twin)]
        if None in now or counter not in before or twin not in before:
            return False
        grew, twin_grew = now[0] - before[counter], now[1] - before[twin]
        return twin_grew - grew > _COUNTERS_APART_KWH

    def apply(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """The payload with every unconfirmed meter drop held back."""
        out = dict(payload)
        now = time.monotonic() if self._resets else 0.0
        before, awaited = self.baseline(), set(self._resets)
        self._zeroed.clear()
        for key, maximum in _METER_MAXIMUMS.items():
            deadline = self._resets.get(key)
            value = _number(out.get(key), maximum)
            if value is None:
                self._drops.pop(key, None)
                continue
            last = self._accepted.get(key)
            # A bare 0 can be a charger that is still starting: it has to repeat.
            unseen = deadline is not None and value > 0 and self._reset_unseen(key, payload, before, awaited)
            if deadline is not None and now >= deadline:
                # The first reading after the deadline still tells a reset the
                # charger was out of reach for, by its twin.
                self._resets.pop(key)
                deadline = None
            dropped = last is not None and value < last
            if dropped and deadline is None and not unseen:
                drops = self._drops.get(key, 0) + 1
                if drops < METER_DROP_CONFIRM_POLLS:
                    self._drops[key] = drops
                    # A stored reading can be older than the one Home Assistant
                    # recorded last: shown again, it would be a dip of its own.
                    if key in self._stored:
                        out.pop(key)
                    else:
                        out[key] = last
                    continue
            # Only a drop the sensors show, to 2 digits, opens their window: a
            # moment they never used would open one after the next restart.
            if unseen or dropped and round(value, 2) < round(last, 2):
                self._reset_at[key] = dt_util.utcnow()
            if unseen and last is not None and value > _PLAIN_DROP * last:
                self._zeroed.add(key)
                out[key] = value = 0.0
            self._accepted[key] = value
            self._stored.discard(key)
            self._drops.pop(key, None)
            if dropped or unseen or value == 0:
                self._resets.pop(key, None)
        return out
