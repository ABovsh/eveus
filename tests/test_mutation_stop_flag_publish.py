"""What an unidentified classic charger publishes the moment /init settles it."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from test_mutation_network_init_state import charger  # noqa: F401 - fixture

_FIXTURES = Path(__file__).parent / "fixtures"


def _main(name: str, **overrides) -> dict:
    return {**json.loads((_FIXTURES / name).read_text()), **overrides}


@pytest.mark.parametrize("flag", [0, 1])
async def test_a_final_init_answer_releases_the_held_reading_at_once(charger, flag):  # noqa: F811
    """No poll is added: the held reading is reparsed when /init settles it."""
    updater = charger.updater
    charger.main = _main("fw151_unknown_state_main.json", evseEnabled=flag)
    charger.init = asyncio.TimeoutError()
    await charger.poll()
    assert updater.snapshot.firmware_pending
    charger.listener.reset_mock()

    charger.init = {}  # a JSON /init without a version: not 1.x or 2.x
    updater._init_fw_retry_at = None
    await updater.async_maybe_fetch_init_firmware()

    assert not updater.write_profile_pending
    assert not updater.snapshot.firmware_pending
    assert updater.snapshot.get_int("evseEnabled") == flag
    charger.listener.assert_called_once()


async def test_a_settled_reading_is_not_republished_by_a_later_final_answer(charger):  # noqa: F811
    """A snapshot taken after identification holds nothing back."""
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


async def test_a_json_init_reply_restarts_the_count_of_garbled_ones(charger):  # noqa: F811
    """Only consecutive non-JSON replies count, across a successful read too."""
    updater = charger.updater
    charger.main = _main("fw151_unknown_state_main.json")
    await charger.poll()
    updater._init_fw_bad_replies = 2
    charger.init = {}
    await updater.async_maybe_fetch_init_firmware()
    assert updater._init_fw_bad_replies == 0
