"""Integration-enforced SOC limit: stop charging at Target SOC.

A coordinator listener. The charger has no knowledge of the car's SOC, so this
is the one limit Home Assistant must enforce itself. It performs the stop by
reusing the existing Stop Charging command (``evseEnabled=1``); it adds no new
stop mechanism. On firing it also emits the ``eveus_soc_limit_reached`` event so
the user can route a notification (Telegram, mobile) with their own automation —
the integration deliberately does not send notifications itself. Fires once per
charging session and re-arms when the session ends. Skips failed/unavailable
polls so stale data can't trip it.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store

from .const import SOC_LIMIT_MIN_TARGET
from .reve import FAMILY_REVE
from .snapshot import EveusSnapshot

_LOGGER = logging.getLogger(__name__)

# Fired on the bus each time the SOC limit stops a charge. Payload:
# {"device_number": int, "soc": int, "target_soc": int}. Report-only — the user
# decides how (or whether) to notify.
EVENT_SOC_LIMIT_REACHED = "eveus_soc_limit_reached"

# A drop in ``sessionEnergy`` larger than this (kWh) means the session counter
# reset — i.e. a new charging session — rather than in-session jitter.
_SESSION_RESET_EPS_KWH = 0.5
# C1: REVE's session clock (GraphQL ``sessionTime``) runs on through a Stop
# (live 2026-12-04: 105 s of Stop, +105 s), so after a gap in the samples it
# must have advanced by the time that passed, or the plug-in changed unseen.
# Checked only across a gap (Home Assistant down, the charger offline), not
# between regular polls, and only on REVE: whether a classic charger's clock,
# or REVE's in a pause the car makes, runs on is not known.
_CLOCK_CHECK_GAP_S = 300.0
_CLOCK_SLACK_S = 120.0
_CLOCK_SLACK_RATIO = 0.05
# In our own Stop the clock is known to run evenly, so a long outage excuses less:
# over a nine-hour session it kept to the wall clock within 0.2 % (live 2026-12-05).
_STOP_SLACK_RATIO = 0.002
# After a restart the counters are compared with those of the Stop, not of the
# last poll: a charge stopped in its first minute leaves a clock so low that a
# power cut's new session is past it at the first poll. Polls missed one by one
# need no patience here, so a much shorter gap already tells.
_RESTORED_CHECK_GAP_S = 60.0
_RESTORED_SLACK_S = 30.0
# After an accepted "Disable limits" write the charger can answer with the old
# flag for a moment, as it does with other settings. As long as the switch
# itself waits out such a reading (``_reconcile_with_device``).
MASTER_SETTLE_SECONDS: Final = 16.0


def session_clock_fell_behind(
    clock: float | None, previous: float | None, elapsed: float,
    *, gap: float = _CLOCK_CHECK_GAP_S, slack: float = _CLOCK_SLACK_S,
    ratio: float = _CLOCK_SLACK_RATIO,
) -> bool:
    """Whether a measured REVE session clock fell behind across a polling gap."""
    if clock is None or previous is None or elapsed <= gap:
        return False
    slack += ratio * elapsed
    return clock - previous < elapsed - slack


def session_clock_fell_behind_in_stop(clock: float, previous: float, elapsed: float) -> bool:
    """The same after a reading in a Stop: REVE's clock is known to run on there."""
    return session_clock_fell_behind(
        clock, previous, elapsed, gap=0.0, slack=_RESTORED_SLACK_S, ratio=_STOP_SLACK_RATIO
    )


def _wall_clock() -> float:
    return time.time()

SOC_LIMIT_STORE_VERSION: Final = 1


def soc_limit_store_key(entry_id: str) -> str:
    """The entry-scoped storage key for the once-per-plug-in stop latch."""
    return f"eveus_soc_limit_{entry_id}"


def stored_nonnegative_number(value: Any) -> float | None:
    """A finite non-negative number read back from storage, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _stored_pending(value: Any) -> tuple[int, float] | None:
    """A stored ``(soc, target)`` of an unconfirmed Stop, else None."""
    if not isinstance(value, list) or len(value) != 2:
        return None
    soc, target = (stored_nonnegative_number(item) for item in value)
    if soc is None or target is None or not 0 < target <= 100:
        return None
    return round(soc), target


def _limits_suspended(snapshot: EveusSnapshot, *, no_master: bool = False) -> bool | None:
    """Tri-state read of the charger's master "Disable limits" switch.

    ``None`` means the field is missing or unusable, i.e. the master state is
    unknown — and the conservative contract is to stand down there rather than
    risk stopping a charge while the master may actually be active. Spelled
    once so the three places that consult it (the poll, the pre-lock re-read
    and the at-the-wire re-check) cannot answer it differently.

    ``no_master``: REVE has no such switch, so its absence there means the
    limits are not suspended.
    """
    value = snapshot.get_int("suspendLimits")
    if value is None:
        return False if no_master else None
    return value != 0


class SocLimitController:
    """Stop charging at Target SOC by reusing the Stop Charging command."""

    @property
    def _no_master(self) -> bool:
        """REVE has no "Disable limits" master switch."""
        return getattr(self._updater, "firmware_family", None) == FAMILY_REVE

    def __init__(self, hass: HomeAssistant, updater, soc_calculator) -> None:
        self._hass = hass
        self._updater = updater
        self._calc = soc_calculator
        self._enabled = False
        # The target latches once the stop is CONFIRMED — the charger itself
        # reports ``evseEnabled == 1`` — not merely once the command POST
        # returned 2xx. (Firmware polarity: ``evseEnabled`` 0 = charging, 1 =
        # stopped; the Stop command sends 1, matching the Stop Charging switch.)
        self._confirmed_target: float | None = None
        # Set (soc, target) once a Stop POST is accepted; the attempt then awaits
        # the charger reporting ``evseEnabled == 1``. Confirmation is attributable
        # to our command (an unrelated unplug leaves ``evseEnabled == 0``), and is
        # held across retries so an end-of-session poll can't lose it. While it is
        # set and the charger is still charging, each active poll re-sends the Stop.
        self._pending: tuple[int, float] | None = None
        self._stop_attempted = False
        # ``sessionEnergy`` observed when the pending Stop was issued. It only
        # grows within a session and resets at a new one, so a later poll showing
        # a smaller value means the boundary was missed (e.g. hidden by failed
        # polls) — the token belongs to the old session and must be discarded
        # before it can be falsely confirmed in the new one.
        self._pending_energy: float | None = None
        # ``sessionTime`` observed when the pending Stop was issued. Like
        # ``sessionEnergy`` it only grows within a session and resets at a new
        # one, but it is independent of how much energy was delivered — so a new
        # session that happens to drop ``sessionEnergy`` by less than the reset
        # epsilon (e.g. 0.4 -> 0.1 kWh) is still caught by its clock resetting.
        self._pending_session_time: float | None = None
        # C1 uses monotonic time in memory and epoch seconds across a restore.
        # Both stamps are read only once _pending_session_time is set, and each
        # path that sets it (_remember_session_time, the restore) sets them too.
        self._session_time_at: float | None = None  # pragma: no mutate - overwritten before any read, see above
        self._sampled_in_stop = False
        self._session_time_monotonic: float | None = None  # pragma: no mutate - overwritten before any read, see above
        # A monotonically increasing "attempt epoch". Each re-arm bumps it so an
        # in-flight _stop() spawned in an older epoch (the switch was toggled or
        # the session changed while its Stop command was awaiting) can neither
        # touch the latch nor emit a duplicate event.
        self._generation = 0
        # Stops begun since the start: tells one of this session from an older one.
        self.stops_begun = 0
        self._stop_task: asyncio.Task | None = None
        # The latch is kept on disk so a restart, or a reload when options are
        # saved, does not stop again a charge the user deliberately resumed. A
        # Stop no poll has confirmed yet is kept too: a reload in those seconds
        # would lose its event and stop the resumed charge once more.
        self._saved_pending: tuple[int, float] | None = None
        self._save_task: asyncio.Task | None = None
        self._store: Store | None = None
        self._stored: dict | None = None
        self._clock_gap_listener: Callable[[], None] | None = None
        # A "Disable limits" write the charger accepted but no poll has shown
        # yet; until one does, the last snapshot still says the limits are on.
        self._suspend_write_accepted = False
        # The poll count when it was accepted: only a later poll read it.
        self._suspend_write_poll: int | None = None
        self._suspend_write_value = False  # pragma: no mutate - read only behind the poll count, which is set with it
        self._suspend_write_time = 0.0  # pragma: no mutate - as above
        # No settled reading has answered that write yet; what the master was then.
        self._suspend_write_open = False
        self._suspended_before_write = False
        self._master_write_listener: Callable[[bool], None] | None = None

    async def async_load(self) -> None:
        """Read the persisted latch; it is applied by ``restore_latch``."""
        entry_id = getattr(getattr(self._updater, "config_entry", None), "entry_id", None)
        if not isinstance(entry_id, str):
            return
        try:
            self._store = Store(
                self._hass, SOC_LIMIT_STORE_VERSION, soc_limit_store_key(entry_id)
            )
            data = await self._store.async_load()
        except Exception as err:  # noqa: BLE001
            # Storage trouble must not block setup; the latch stays in memory.
            self._store = None
            _LOGGER.debug("Could not load SOC limit latch: %s", type(err).__name__)
            return
        self._stored = data if isinstance(data, dict) else None

    def restore_latch(self) -> None:
        """Re-apply the persisted latch once the SOC switch state is known.

        Called by the switch after ``set_enabled``: a switch that restored off
        discards the stored latch, as turning the limit off always does.
        """
        data, self._stored = self._stored, None
        if not data:
            return
        target = stored_nonnegative_number(data.get("target"))
        if target is not None and not 0 < target <= 100:
            target = None
        pending = _stored_pending(data.get("pending"))
        if not self._enabled or (target is None and pending is None):
            self._persist()  # nothing valid to keep: drop the stored latch
            return
        self._confirmed_target = target
        self._pending = self._saved_pending = pending
        self._stop_attempted = pending is not None
        self._pending_energy = stored_nonnegative_number(data.get("energy"))
        self._pending_session_time = stored_nonnegative_number(data.get("session_time"))
        self._session_time_at = stored_nonnegative_number(data.get("session_time_at"))
        self._session_time_monotonic = None
        self._sampled_in_stop = data.get("in_stop") is True

    def note_limits_suspended(self, suspended: bool) -> None:
        """Remember a "Disable limits" write the charger has just accepted."""
        if not self._suspend_write_open:
            self._suspended_before_write = self._updater.snapshot.get_int("suspendLimits") == 1
        elif suspended is not self._suspend_write_value:
            self._suspended_before_write = self._suspend_write_value
        # The same write again: what the charger was before the first one counts.
        self._suspend_write_accepted = suspended
        self._suspend_write_poll = self._updater.polls_started
        self._suspend_write_value = suspended
        self._suspend_write_time = time.monotonic()
        self._suspend_write_open = True
        if self._master_write_listener is not None:
            self._master_write_listener(suspended)

    def note_new_session(self) -> None:
        """The meters show another session, whose clock had already passed the
        last one read: the stop belonged to the one before."""
        if self._stored:
            self._stored = None
            self._persist()
        self._rearm()

    def note_resumed(self) -> None:
        """Stop Charging was released here after the limit's own Stop was sent.

        Until a poll shows that Stop it is sent again, which would stop the
        charge the person has just resumed.
        """
        if self._pending is not None and self._stop_attempted:
            self._emit_reached(*self._pending)

    @property
    def master_sample_is_stale(self) -> bool:
        """Whether the poll shows the master as it was before the last write."""
        if self._suspend_write_poll is None:
            return False
        if self._updater.polls_started <= self._suspend_write_poll:
            return True
        return (
            self._updater.snapshot.get_int("suspendLimits") == int(not self._suspend_write_value)
            and time.monotonic() - self._suspend_write_time < MASTER_SETTLE_SECONDS
        )

    def master_write_ignored(self, suspended: bool) -> bool:
        """Whether this settled reading shows that the last accepted write never
        took effect, rather than that someone switched the master since.

        Asked once per settled reading: the first one closes the question.
        """
        ignored = (
            self._suspend_write_open
            and suspended is not self._suspend_write_value
            and suspended is self._suspended_before_write
        )
        self._suspend_write_open = False
        return ignored

    def listen_for_master_write(self, listener: Callable[[bool], None]) -> Callable[[], None]:
        """Tell the SOC switch about accepted master changes between polls."""
        self._master_write_listener = listener

        def remove() -> None:
            if self._master_write_listener is listener:
                self._master_write_listener = None

        return remove

    def listen_for_clock_gap(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Let Initial SOC reconcile a missed replug before enforcing the limit."""
        self._clock_gap_listener = listener

        def remove() -> None:
            if self._clock_gap_listener is listener:
                self._clock_gap_listener = None

        return remove

    def _persist(self) -> None:
        """Write (or drop) the latch; one write per change, never per poll."""
        store = self._store
        self._saved_pending = self._pending
        if store is None:
            return
        if self._confirmed_target is None and self._pending is None:
            # An empty record, not a file removal: saves go through the
            # store's write lock in order, a removal could overtake a save
            # still on its way to the disk and leave a stale latch behind.
            self._save_task = self._hass.async_create_task(store.async_save({}))
            return
        self._save_task = self._hass.async_create_task(store.async_save(self._record()))

    def _record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "target": self._confirmed_target,
            "energy": self._pending_energy,
            "session_time": self._pending_session_time,
            "session_time_at": self._session_time_at,
            "in_stop": self._sampled_in_stop,
        }
        if self._pending is not None and self._stop_attempted:
            record["pending"] = list(self._pending)
        return record

    def _worth_saving(self) -> bool:
        """A Stop still queued was never sent: a later one is not ours."""
        return self._confirmed_target is not None or (
            self._pending is not None and self._stop_attempted
        )

    async def async_save_at_stop(self, _event: Any = None) -> None:
        """Keep the last session clock as Home Assistant stops.

        The record otherwise holds the clock of the Stop. A car plugged in while
        Home Assistant restarts can be past that one, but not past the last.
        """
        if self._store is not None and self._worth_saving():
            await self._store.async_save(self._record())

    def set_enabled(self, enabled: bool) -> None:
        """Enable/disable enforcement; re-arm only on an actual change.

        Idempotent: a redundant enable (e.g. an automation re-asserting the
        switch on every tick) must not re-arm and re-stop a session already
        limited.
        """
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self._rearm()

    async def async_shutdown(self) -> None:
        """Stop enforcing and cancel any in-flight Stop before the entry unloads.

        Registered via ``entry.async_on_unload`` so a Stop command queued/awaiting
        when the config entry reloads or is removed cannot still POST to the
        charger after this integration instance is gone (``hass.async_create_task``
        is not bound to the entry lifecycle by Home Assistant).
        """
        self._enabled = False
        self._clock_gap_listener = None
        self._master_write_listener = None
        self._suspend_write_accepted = False
        self._suspend_write_poll = None
        task, saving = self._stop_task, self._save_task
        # Unloading must not forget the latch: the next setup restores it, with
        # the last session clock (see async_save_at_stop). A pending Stop too: it
        # was sent, and its reply may still be on the way.
        if self._worth_saving():
            self._persist()
        self._rearm(persist=False)  # bumps the generation and cancels the in-flight task
        # The saves too: removing the entry deletes the file right after this.
        running = [item for item in (task, saving, self._save_task) if item is not None]
        if running:
            await asyncio.gather(*running, return_exceptions=True)

    def _rearm(self, *, keep_confirmed: bool = False, persist: bool = True) -> None:
        """Invalidate any in-flight Stop and optionally keep the confirmed target."""
        had_latch = not keep_confirmed and self._confirmed_target is not None
        if not keep_confirmed:
            self._confirmed_target = None
        self._drop_pending()
        if persist and (had_latch or self._saved_pending is not None):
            self._persist()
        self._stop_attempted = False
        self._generation += 1
        if self._stop_task is not None and not self._stop_task.done():
            self._stop_task.cancel()
        self._stop_task = None

    def _drop_pending(self) -> None:
        self._pending = None
        if self._confirmed_target is None:
            self._pending_energy = None
            self._remember_session_time(None)

    def _clear_pending(self) -> None:
        """Drop the unconfirmed Stop, on disk too when it was saved."""
        self._drop_pending()
        if self._saved_pending is not None:
            self._persist()

    def _save_pending(self) -> None:
        """Keep an unconfirmed Stop across a reload; a repeated one is not saved again."""
        if self._pending is not None and self._pending != self._saved_pending:
            self._persist()

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def target_soc(self) -> float | None:
        return self._calc.target_soc

    @property
    def target_below_minimum(self) -> bool:
        """Whether Target SOC is set below the minimum the limit stops at."""
        target = self._calc.target_soc
        return target is not None and target < SOC_LIMIT_MIN_TARGET

    def process(self) -> None:
        """Evaluate the latest successful poll and fire the stop if due."""
        if (
            self._suspend_write_accepted
            and self._updater.available
            and self._updater.last_update_success
            and not self.master_sample_is_stale
        ):
            # This poll started after the "Disable limits" write was accepted,
            # so its snapshot shows it; one already running read the charger
            # before it.
            self._suspend_write_accepted = False
        if (
            not self._enabled
            or not self._updater.available
            or not self._updater.last_update_success
        ):
            return
        snapshot = self._updater.snapshot
        # The charger's master switch ("Disable limits", ``suspendLimits``)
        # overrides every limit, including this HA-enforced one; stand down before
        # confirming or issuing a Stop. This mirrors how the charger treats its
        # own Time/Energy/Cost limits, verified live on R3.05.2:
        #   suspendLimits 0->1  -> the charger clears each native enable flag
        #                          (timeLimitS/energyLimitS/moneyLimitS -> 0), and
        #                          the SOC switch follows to off on the same edge.
        #   while suspended     -> a limit (incl. this SOC switch) CAN be enabled
        #                          again but has no effect on the session.
        #   suspendLimits 1->0  -> whatever limits are enabled become active again;
        #                          no auto-enable of a limit you left off.
        # Require a clean 0 to enforce: a missing/malformed/out-of-domain
        # suspendLimits means the master state is unknown, and the conservative
        # safety contract is to stand down rather than risk stopping while the
        # master may actually be active.
        plugged = snapshot.plugged_in
        limits_active = _limits_suspended(snapshot, no_master=self._no_master) is False
        if not limits_active and plugged is not False:
            return
        # `session_active is True` is exactly the old `state in
        # SESSION_ACTIVE_STATES`: the Error state and an unmapped firmware code
        # both answer None there, which is not an active session either.
        active = snapshot.session_active is True
        evse_enabled = snapshot.get_int("evseEnabled")
        energy = snapshot.session_energy_kwh
        session_time = snapshot.session_time_s
        measured = getattr(self._updater, "session_energy_measured", True)
        # A counter reset while plugged in identifies a new session even
        # when the unplug was missed. REVE's /main fallback can carry old
        # counters, so only measured samples can re-arm the latch this way.
        if plugged is True and measured and (
            self._pending is not None or self._confirmed_target is not None
        ):
            energy_reset = (
                self._pending_energy is not None
                and energy is not None
                and energy < self._pending_energy - _SESSION_RESET_EPS_KWH
            )
            time_reset = (
                self._pending_session_time is not None
                and session_time is not None
                and session_time < self._pending_session_time
            )
            clock_gap = not time_reset and self._clock_fell_behind(session_time)
            if energy_reset or time_reset or clock_gap:
                self._rearm()
                if clock_gap and self._clock_gap_listener is not None:
                    self._clock_gap_listener()
        # Follow the counters, so a plug-in missed between polls shows as a
        # counter that went down against the last poll rather than against the
        # moment of the Stop. Before the Stop is confirmed, for its record too:
        # after a crash that record is all there is.
        if (
            plugged is True
            and measured
            and (self._pending is not None or self._confirmed_target is not None)
        ):
            if energy is not None:
                self._pending_energy = energy
            if session_time is not None:
                self._remember_session_time(session_time, in_stop=evse_enabled == 1)
        target = self._calc.target_soc
        # Attributable, causal confirmation: we issue Stop only while the charger
        # reports ``evseEnabled == 0`` (below), so a later 1 IS the 0->1 transition
        # our command caused — not a pre-existing/stale 1 and not an unplug (which
        # leaves it 0). Checked before the session-over return so a stop that ends
        # the session in the same poll is still confirmed, and before a raised
        # Target SOC can withdraw the token: the Stop was real, for its own target.
        if (
            limits_active
            and self._pending is not None
            and self._stop_attempted
            and evse_enabled == 1
            and getattr(self._updater, "stop_readback", True)
        ):
            self._emit_reached(*self._pending)
        if self._pending is not None and target is not None and target > self._pending[1]:
            # A late reply for the old target cannot confirm the new one.
            self._rearm(keep_confirmed=True)
        if plugged is False:
            if (
                self._confirmed_target is not None
                or self._pending is not None
                or self._stop_task is not None
            ):
                self._rearm()
            return
        if not active:
            # Stop, Charge Complete and a temporary fault can all interrupt
            # charging while the same plug-in cycle continues.
            return
        # Active session from here. SOC enforcement needs a known charge state.
        if evse_enabled is None:
            # No boundary to handle in an active poll, so skipping loses nothing;
            # ``_pending`` (if any) stays armed for a later complete poll.
            return
        if self._stop_task is not None and not self._stop_task.done():
            # A Stop is mid-flight; wait for it before deciding anything.
            return
        if evse_enabled != 0:
            # Charging is already stopped — nothing to stop, and issuing now would
            # let a 1 we did NOT cause be misread as our confirmation. Wait until we
            # observe it charging.
            return
        # ``_pending`` is intentionally NOT cleared here: it is the confirmation
        # token and is held across retries. While it is set and the charger is
        # still charging (no evseEnabled==1 yet), we fall through and re-send Stop.
        # Below the minimum every real SOC is already past the target: treat it
        # as unset rather than stopping the charge the instant it starts. The
        # switch turns itself off for such a target; this covers the moment
        # between the two.
        if target is None or target < SOC_LIMIT_MIN_TARGET:
            return
        if self._confirmed_target is not None and target <= self._confirmed_target:
            return
        if energy is None:
            # The snapshot already rejected a negative or impossible reading,
            # so "absent" and "unusable" are the same answer here.
            return
        if not measured:
            # REVE's /main fallback shows the last GraphQL session for a while;
            # after a replug the integration did not see, that is the previous
            # session's energy. Stop only on a counter this poll measured.
            return
        # Use the EXACT SOC percent for the target comparison, not the rounded
        # display percent: on a large battery a rounded-up percent reaches the
        # target up to ~0.5% before the battery actually does, stopping early.
        current = self._calc.get_soc_percent_exact(energy)
        if current is None or current < target:
            return
        # At/above target and charging enabled: hand off to _stop(). Record the
        # session's energy so the token can be bound to this session.
        generation = self._generation
        self._stop_task = self._hass.async_create_task(
            self._stop(generation, round(current), target, energy, session_time)
        )

    def _remember_session_time(
        self, session_time: float | None, *, in_stop: bool = False
    ) -> None:
        """Record a live sample and its clock stamps, or clear the sample."""
        self._pending_session_time = session_time
        self._sampled_in_stop = in_stop
        self._session_time_at = None if session_time is None else _wall_clock()
        self._session_time_monotonic = None if session_time is None else time.monotonic()

    def _clock_fell_behind(self, session_time: float | None) -> bool:
        """Whether REVE's session clock advanced less, across a gap in the
        samples, than the time that passed: the plug-in changed unseen (C1)."""
        if (
            not self._no_master
            or session_time is None
            or self._pending_session_time is None
        ):
            return False
        if self._session_time_monotonic is not None:
            elapsed = time.monotonic() - self._session_time_monotonic
            if self._pending_session_time < _CLOCK_CHECK_GAP_S and (
                self._sampled_in_stop or self._pending is not None
            ):
                # A charge stopped in its first minutes has a clock so low that
                # after a power cut the new one is past it at the next poll. In
                # our Stop the clock is known to run on, so one poll tells.
                return session_clock_fell_behind_in_stop(
                    session_time, self._pending_session_time, elapsed
                )
        elif self._session_time_at is not None:
            return session_clock_fell_behind(
                session_time, self._pending_session_time, _wall_clock() - self._session_time_at,
                gap=_RESTORED_CHECK_GAP_S, slack=_RESTORED_SLACK_S,
                ratio=_STOP_SLACK_RATIO if self._sampled_in_stop else _CLOCK_SLACK_RATIO,
            )
        else:
            return False
        return session_clock_fell_behind(session_time, self._pending_session_time, elapsed)

    def _stop_still_due(self, generation: int) -> bool:
        """Whether this Stop may still be transmitted, checked at the wire.

        Cancellation on re-arm and the pre-lock ``suspendLimits`` read cannot
        cover a Stop that waits behind another command or a retry backoff: a
        poll meanwhile can turn "Disable limits" on (``process()`` only stands
        down, it does not cancel), and a cancellation can lose the race with the
        lock hand-off. Re-read everything against the latest poll.
        """
        if (
            generation != self._generation
            or not self._enabled
            or not self._updater.available
            or not self._updater.last_update_success
            or not getattr(self._updater, "session_energy_measured", True)
        ):
            return False
        snapshot = self._updater.snapshot
        energy = snapshot.session_energy_kwh
        clock = snapshot.session_time_s
        target = self._calc.target_soc
        if (
            _limits_suspended(snapshot, no_master=self._no_master) is not False
            or self._suspend_write_accepted
            or snapshot.session_active is not True
            or snapshot.get_int("evseEnabled") != 0
            or energy is None
            or target is None
            or target < SOC_LIMIT_MIN_TARGET
            or (self._confirmed_target is not None and target <= self._confirmed_target)
            or (self._pending_energy is not None
                and energy < self._pending_energy - _SESSION_RESET_EPS_KWH)
            or (self._pending_session_time is not None and clock is not None
                and clock < self._pending_session_time)
        ):
            return False
        current = self._calc.get_soc_percent_exact(energy)
        if current is None or current < target:
            return False
        # The decision uses live inputs; the eventual event must describe that
        # same decision rather than the target/SOC captured before queueing.
        self._pending = (round(current), target)
        # This synchronous preflight is called immediately before the HTTP
        # attempt, after queueing and pacing. A provisional queued token alone
        # cannot attribute an external Stop to SOC enforcement.
        self._stop_attempted = True
        return True

    def _emit_reached(self, soc: int, target: float) -> None:
        """Latch the exact target and report the confirmed Stop."""
        self._confirmed_target = target
        self._pending = None
        self._persist()
        self._hass.bus.async_fire(
            EVENT_SOC_LIMIT_REACHED,
            {
                "device_number": getattr(self._updater, "device_number", 1),
                "soc": soc,
                # The decision used this exact target, so report it unrounded.
                "target_soc": int(target) if float(target).is_integer() else target,
            },
        )
        _LOGGER.debug("SOC limit confirmed stopped (%s%% >= %s%%)", soc, target)

    async def _stop(
        self,
        generation: int,
        soc: int,
        target: float,
        energy: float,
        session_time: float | None = None,
    ) -> None:
        """Send the existing Stop Charging command; confirm before notifying.

        Generation-guarded: if the limit was toggled or the session changed while
        the command was awaiting, this attempt has been superseded — it touches
        nothing. A successful POST only proves the charger ACCEPTED the request,
        not that charging stopped, so it marks the attempt ``_pending`` rather than
        emitting the event; ``process()`` confirms via the charger reporting
        ``evseEnabled == 1`` (and re-sends each poll until it does). A failed POST
        leaves no pending mark so the next poll simply retries.
        """
        # Home Assistant starts this task eagerly, inside the poll's listener
        # loop, and the preflight below can reach the wire before yielding.
        # Yield first so every listener of this poll runs: Initial SOC fills
        # from the car in its entity listener, which runs after this one once
        # the entity is re-added (e.g. renamed).
        await asyncio.sleep(0)  # pragma: no mutate - any yield lets the listeners run first
        # Record the attempt BEFORE awaiting the command: a poll that completes
        # while the POST is in flight can observe ``evseEnabled == 1`` (the stop
        # already took effect at the charger) and must be able to confirm it —
        # otherwise the boundary re-arm would cancel this task and lose the event.
        # Bound to this session's energy so a missed boundary can't carry it over.
        if self._pending is None:
            self._stop_attempted = False
            self.stops_begun += 1
            self._pending = (soc, target)
            self._pending_energy = energy
            if session_time is not None or self._confirmed_target is None:
                self._remember_session_time(session_time)
        # process() only checked suspendLimits when it scheduled this task; a
        # poll that toggled "Disable limits" on while this task was queued
        # would otherwise never be re-consulted, and the command below would
        # violate the same stand-down contract process() enforces on every
        # other poll. Re-read the latest data right before POSTing.
        if (
            _limits_suspended(self._updater.snapshot, no_master=self._no_master) is True
            or self._suspend_write_accepted
        ):
            self._clear_pending()
            _LOGGER.debug("SOC-limit Stop aborted: suspendLimits enabled mid-flight")
            return
        try:
            # evseEnabled=1 is the Stop command (0 = keep charging); this matches
            # the Stop Charging switch, not the field's misleading name.
            stopped = await self._updater.send_command(
                "evseEnabled", 1, preflight=lambda: self._stop_still_due(generation)
            )
        except asyncio.CancelledError:
            raise
        except ConfigEntryAuthFailed:
            # The charger rejected our credentials. Unlike an entity service call,
            # this background task can't propagate the 401 to Home Assistant, so
            # the reauth flow would never start and charging could continue past
            # target until a later poll also 401s. Withdraw the provisional token
            # and start reauth explicitly through the config entry.
            if generation == self._generation:
                self._clear_pending()
            entry = getattr(self._updater, "config_entry", None)
            if entry is not None:
                entry.async_start_reauth(self._hass)
            _LOGGER.debug("SOC-limit Stop hit auth failure; started reauth")
            return
        except Exception as err:  # noqa: BLE001 - retry on any command failure
            stopped = False  # pragma: no mutate - only read as `not stopped`; None is falsy too
            _LOGGER.debug("SOC-limit Stop failed (%s)", type(err).__name__)
        if generation != self._generation:
            # Superseded by a re-arm; do not disturb the current epoch.
            return
        if not stopped:
            # Read before any await: the next command resets it.
            if self._updater.command_reply_lost is True and self._pending is not None:
                # The Stop went out but its outcome is unknown (no reply, a
                # 5xx to the end of the retries or an unreadable reply). It may
                # still have taken effect: keep the token, so the next poll
                # showing evseEnabled == 1 confirms it as ours, and re-send
                # while the charger is still charging.
                self._stop_attempted = True
                self._save_pending()
                _LOGGER.debug("SOC-limit Stop unanswered; awaiting the next poll")
                return
            # Vetoed before the wire or rejected: withdraw the provisional token
            # (unless a poll already confirmed it while the command was in
            # flight) so a later unrelated 1 can't confirm a stop that never
            # happened; the next poll retries.
            self._clear_pending()
            _LOGGER.debug("SOC-limit Stop not accepted; will retry")
            return
        self._stop_attempted = True
        self._save_pending()
        _LOGGER.debug("SOC-limit Stop sent (%s%% >= %s%%); awaiting confirm", soc, target)
