"""Find a new charging session that the session clock cannot show.

The clock and the meters of a session start over at each plug-in and at each
restart of the charger. After a gap in the readings the next session's clock can
already be past the one read last. The lifetime meter tells instead: what it had
at the start of the session is higher for a later one.
"""
from __future__ import annotations

import time
from typing import Final

# The two meters run together within a session; on a real charger they differ by
# up to 0.09 kWh between readings.
_METERS_APART_KWH: Final = 0.12
# Readings closer than this leave no room for a session nobody saw.
_READINGS_GAP_SECONDS: Final = 90


class SessionStart:
    """What the lifetime meter had when the running session began."""

    def __init__(self) -> None:
        self.total: float | None = None
        # When it was last confirmed; None for one restored after a restart.
        self._seen: float | None = None

    @property
    def restored(self) -> bool:
        """Whether nothing was read yet since a restart of Home Assistant."""
        return self.total is not None and self._seen is None

    def restore(self, total: float | None) -> None:
        self.total, self._seen = total, None

    def forget(self) -> None:
        self.restore(None)

    def note(self, total: float | None, energy: float) -> None:
        """Keep a reading of the running session."""
        if total is not None:
            self.total, self._seen = total - energy, time.monotonic()

    def moved(self, total: float | None, energy: float) -> float | None:
        """What was delivered before this session since the one noted last (kWh).

        0 for the same session. None when nothing can be told: the lifetime
        meter is missing or lower, as on a charger that has just booted.
        """
        if self.total is None or (
            self._seen is not None and time.monotonic() - self._seen < _READINGS_GAP_SECONDS
        ):
            return 0.0
        moved = None if total is None else total - energy - self.total
        if moved is None or moved < -_METERS_APART_KWH:
            return None
        return moved if moved > _METERS_APART_KWH else 0.0
