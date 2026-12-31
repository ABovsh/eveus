"""Find a new charging session that the session clock cannot show.

The clock and the meters of a session start over at each plug-in and at each
restart of the charger. After a gap in the readings the next session's clock can
already be past the one read last. Counter A tells instead: what it had at the
start of the session is higher for a later one. On the chargers recorded it counts
exactly what the session meter does. The lifetime meter can run ahead of it, which
after a long gap looks like another session, so it is not asked. A reset of counter A
during such a gap hides the new session.
"""
from __future__ import annotations

import math
import time
from typing import Any, Final

# The two meters run together within a session. They are rounded and can be read
# a moment apart.
_METERS_APART_KWH: Final = 0.12
# Readings closer than this leave no room for a session nobody saw.
_READINGS_GAP_SECONDS: Final = 90
# Nor does this leave room for another car to take as much as the last one had.
_ANOTHER_CAR_SECONDS: Final = 300
# A session older than the last reading, by more than the clocks can differ.
_OLDER_SESSION_SECONDS: Final = 60


def stored_start(value: Any) -> float | None:
    """A saved session start. It is below 0 when counter A was reset in the session."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if abs(value) < 1e9 and math.isfinite(value) else None


def counter_a(updater: Any) -> float | None:
    """Counter A as the charger tells it now: not one kept while a drop waits
    to be confirmed, as when the charger has just booted with 0."""
    held = "IEM1" in getattr(updater, "held_meters", ())
    return None if held else updater.snapshot.get("IEM1")


class SessionStart:
    """What counter A had when the running session began."""

    def __init__(self) -> None:
        self.counter: float | None = None
        # When it was last confirmed; None for one restored after a restart.
        self._seen: float | None = None
        # The same as a Unix time, which a restart of Home Assistant keeps.
        self.noted_at: float | None = None
        # What the session had taken by then (kWh).
        self.energy: float | None = None

    @property
    def restored(self) -> bool:
        """Whether nothing was read yet since a restart of Home Assistant."""
        return self.counter is not None and self._seen is None

    def restore(
        self, counter: float | None, noted_at: float | None = None, energy: float | None = None
    ) -> None:
        self.counter, self._seen, self.noted_at, self.energy = counter, None, noted_at, energy

    def forget(self) -> None:
        self.restore(None)

    def note(self, counter: float | None, energy: float) -> None:
        """Keep a reading of the running session."""
        if counter is not None:
            self.counter, self._seen = counter - energy, time.monotonic()
            self.noted_at, self.energy = time.time(), energy

    def continues(self, counter: float | None, energy: float | None) -> bool:
        """Whether counter A shows that this is the session noted last.

        Then a clock that seems to lag tells nothing: the server's clock was
        corrected, or Home Assistant was slow to handle a reading. The next
        session begins higher by all this one took, so one that had hardly
        begun cannot be told from it. Nor can one that began at 0: a counter
        reset at every plug-in shows that for each car, so then only a short
        gap tells.
        """
        short = self._seen is not None and time.monotonic() - self._seen <= _ANOTHER_CAR_SECONDS
        return (
            None not in (counter, energy, self.counter, self.energy)
            and self.energy > 2 * _METERS_APART_KWH and energy >= self.energy
            and abs(counter - energy - self.counter) <= _METERS_APART_KWH
            and (short or abs(self.counter) > _METERS_APART_KWH)
        )

    def began_after(self, clock: float) -> float | None:
        """Seconds from the last reading noted to the start of a session whose
        clock now shows ``clock``."""
        if self._seen is not None:
            return time.monotonic() - self._seen - clock
        return None if self.noted_at is None else time.time() - self.noted_at - clock

    def delivered(self, counter: float | None, energy: float) -> float | None:
        """What went between the two session starts (kWh); None when a charger
        that has just booted does not tell, and 0 when counter A was reset."""
        if counter is None or self.counter is None:
            return None
        by_counter = counter - energy - self.counter
        return max(by_counter, 0.0)

    def moved(
        self, counter: float | None, energy: float, clock: float | None = None
    ) -> float | None:
        """What was delivered before this session since the one noted last (kWh).

        0 for the same session, as one whose clock is older than the last
        reading always is, whatever its meters do. None when nothing can be told.
        """
        if self.counter is None or (
            self._seen is not None and time.monotonic() - self._seen < _READINGS_GAP_SECONDS
        ):
            return 0.0
        if clock is not None:
            began_after = self.began_after(clock)
            if began_after is not None and began_after < -_OLDER_SESSION_SECONDS:
                return 0.0
        moved = self.delivered(counter, energy)
        if moved is None:
            return None
        return moved if moved > _METERS_APART_KWH else 0.0
