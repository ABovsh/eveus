"""Find a new charging session that the session clock cannot show.

The clock and the meters of a session start over at each plug-in and at each
restart of the charger. After a gap in the readings the next session's clock can
already be past the one read last. Counter A tells instead: what it had at the
start of the session is higher for a later one. On the chargers recorded (1.33 and
REVE) it counts exactly what the session meter does. The lifetime meter does not:
on 1.33 it takes about 14 % more, which after a long gap looks like another
session. When someone resets counter A meanwhile, nothing can be told.
"""
from __future__ import annotations

import time
from typing import Final

# The two meters run together within a session. They are rounded and can be read
# a moment apart.
_METERS_APART_KWH: Final = 0.12
# Readings closer than this leave no room for a session nobody saw.
_READINGS_GAP_SECONDS: Final = 90
# A session older than the last reading, by more than the clocks can differ.
_OLDER_SESSION_SECONDS: Final = 60


class SessionStart:
    """What counter A had when the running session began."""

    def __init__(self) -> None:
        self.counter: float | None = None
        # When it was last confirmed; None for one restored after a restart.
        self._seen: float | None = None
        # The same as a Unix time, which a restart of Home Assistant keeps.
        self.noted_at: float | None = None

    @property
    def restored(self) -> bool:
        """Whether nothing was read yet since a restart of Home Assistant."""
        return self.counter is not None and self._seen is None

    def restore(self, counter: float | None, noted_at: float | None = None) -> None:
        self.counter, self._seen, self.noted_at = counter, None, noted_at

    def forget(self) -> None:
        self.restore(None)

    def note(self, counter: float | None, energy: float) -> None:
        """Keep a reading of the running session."""
        if counter is not None:
            self.counter, self._seen = counter - energy, time.monotonic()
            self.noted_at = time.time()

    def began_after(self, clock: float) -> float | None:
        """Seconds from the last reading noted to the start of a session whose
        clock now shows ``clock``."""
        return None if self.noted_at is None else time.time() - self.noted_at - clock

    def moved(
        self, counter: float | None, energy: float, clock: float | None = None
    ) -> float | None:
        """What was delivered before this session since the one noted last (kWh).

        0 for the same session, as one whose clock is older than the last
        reading always is, whatever its meters do. None when nothing can be told: the counter is
        missing or lower, as on a charger that has just booted.
        """
        if self.counter is None or (
            self._seen is not None and time.monotonic() - self._seen < _READINGS_GAP_SECONDS
        ):
            return 0.0
        if clock is not None:
            began_after = self.began_after(clock)
            if began_after is not None and began_after < -_OLDER_SESSION_SECONDS:
                return 0.0
        moved = None if counter is None else counter - energy - self.counter
        if moved is None or moved < -_METERS_APART_KWH:
            return None
        return moved if moved > _METERS_APART_KWH else 0.0
