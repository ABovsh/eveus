"""The Stop flag withheld while a classic charger is unidentified, and its
publication the moment /init settles the firmware (4.34.1 mutation ratchet)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from custom_components.eveus.soc_limit import session_clock_fell_behind
from test_mutation_network_init_state import charger  # noqa: F401 - fixture

_FIXTURES = Path(__file__).parent / "fixtures"


def _main(name: str, **overrides) -> dict:
    return {**json.loads((_FIXTURES / name).read_text()), **overrides}


@pytest.mark.parametrize("flag", [0, 1])
async def test_a_poll_before_identification_withholds_the_stop_flag(charger, flag):  # noqa: F811
    """The switch guard is not the only defence: the snapshot itself has no flag."""
    updater = charger.updater
    charger.main = _main("fw151_unknown_state_main.json", evseEnabled=flag)
    charger.init = asyncio.TimeoutError()
    await charger.poll()
    assert updater.write_profile_pending
    assert updater.data["evseEnabled"] == flag
    assert updater.snapshot.get_int("evseEnabled") is None


@pytest.mark.parametrize("flag", [0, 1])
async def test_a_final_init_answer_publishes_the_withheld_stop_flag_at_once(charger, flag):  # noqa: F811
    """No poll is added: the held reading is reparsed when /init settles it."""
    updater = charger.updater
    charger.main = _main("fw151_unknown_state_main.json", evseEnabled=flag)
    charger.init = asyncio.TimeoutError()
    await charger.poll()
    assert updater.snapshot.get_int("evseEnabled") is None
    charger.listener.reset_mock()

    charger.init = {}  # a JSON /init without a version: not 1.x or 2.x
    updater._init_fw_retry_at = None
    await updater.async_maybe_fetch_init_firmware()

    assert not updater.write_profile_pending
    assert updater.snapshot.get_int("evseEnabled") == flag
    charger.listener.assert_called_once()


async def test_a_published_flag_is_not_republished_by_a_later_final_answer(charger):  # noqa: F811
    """A snapshot that already has the flag withholds nothing."""
    updater = charger.updater
    charger.main = _main("fw151_unknown_state_main.json", evseEnabled=1)
    charger.init = {}
    await charger.poll()
    await updater.async_maybe_fetch_init_firmware()
    await charger.poll()
    assert updater.snapshot.get_int("evseEnabled") == 1
    charger.listener.reset_mock()

    updater._publish_resolved_init_state()

    charger.listener.assert_not_called()


async def test_the_deferred_state_publish_keeps_the_stop_flag_withheld(charger):  # noqa: F811
    """After three failed probes the state is shown, the Stop flag still is not."""
    updater = charger.updater
    charger.main = _main("fw133_charging_main.json")
    charger.init = asyncio.TimeoutError()
    await charger.poll()
    for _ in range(3):
        updater._init_fw_retry_at = None
        await updater.async_maybe_fetch_init_firmware()
    assert updater.snapshot.state is not None
    assert updater.write_profile_pending
    assert updater.data["evseEnabled"] in (0, 1)
    assert updater.snapshot.get_int("evseEnabled") is None


async def test_a_json_init_reply_restarts_the_count_of_garbled_ones(charger):  # noqa: F811
    """Only consecutive non-JSON replies count, across a successful read too."""
    updater = charger.updater
    charger.main = _main("fw151_unknown_state_main.json")
    await charger.poll()
    updater._init_fw_bad_replies = 2
    charger.init = {}
    await updater.async_maybe_fetch_init_firmware()
    assert updater._init_fw_bad_replies == 0


@pytest.mark.parametrize("clock, previous", [(None, 100.0), (100.0, None)])
def test_a_missing_session_clock_never_reads_as_fallen_behind(clock, previous):
    assert session_clock_fell_behind(clock, previous, 10_000.0) is False
