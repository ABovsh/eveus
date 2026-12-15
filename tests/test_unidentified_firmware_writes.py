"""S1-04: a write is not sent in a guessed form while the firmware is unidentified."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.exceptions import HomeAssistantError

from conftest import TEST_HOST, disable_state_writes
from custom_components.eveus import common_network as net
from custom_components.eveus.number import GLOBAL_LIMIT_NUMBERS, EveusSetpointNumber
from test_reve_firmware import _Response, _load


async def _write(init_answers: bool) -> tuple[list, BaseException | None]:
    sent = []

    def post(url, **kwargs):
        if url.endswith("/main"):
            return _Response(200, _load("fw151_unknown_state_main.json"))
        if url.endswith("/init"):
            if not init_answers:
                raise TimeoutError
            return _Response(200, _load("fw151_init.json"))
        assert url.endswith("/pageEvent")
        sent.append((kwargs["headers"].get("pageEvent"), kwargs["data"]))
        return _Response(200, "OK")

    error = None
    with patch.object(net, "async_get_clientsession", return_value=SimpleNamespace(post=post)), \
         patch.object(net, "async_call_later", lambda *args: (lambda: None)):
        updater = net.EveusUpdater(TEST_HOST, "", "", SimpleNamespace(loop=None, is_stopping=False), model="16A")
        await updater.async_refresh()
        assert updater.last_update_success
        await updater.async_maybe_fetch_init_firmware()
        description = next(d for d in GLOBAL_LIMIT_NUMBERS if d.command == "energyLimit")
        entity = EveusSetpointNumber(updater, description)
        disable_state_writes(entity)
        try:
            await entity.async_set_native_value(10)
        except HomeAssistantError as err:
            error = err
    return sent, error


def test_an_identified_1_51_gets_its_own_form() -> None:
    assert asyncio.run(_write(True)) == ([("energyLimit", "energyLimit=10")], None)


def test_an_unidentified_charger_refuses_the_write_instead_of_guessing() -> None:
    sent, error = asyncio.run(_write(False))
    assert sent == []
    assert error is not None and "not identified" in str(error)
    # /init is asked again only every five minutes after a failure.
    assert "in a minute" not in str(error) and "few minutes" in str(error)
    assert net._INIT_RETRY_SECONDS >= 180


def test_a_button_or_stop_is_refused_too_while_the_firmware_is_unidentified() -> None:
    """Every write takes a firmware-specific form on 1.x, not only the numbers."""
    sent = []

    def post(url, **kwargs):
        if url.endswith("/main"):
            return _Response(200, _load("fw151_unknown_state_main.json"))
        if url.endswith("/init"):
            raise TimeoutError
        sent.append(kwargs["data"])
        return _Response(200, "OK")

    async def run():
        with patch.object(net, "async_get_clientsession", return_value=SimpleNamespace(post=post)), \
             patch.object(net, "async_call_later", lambda *args: (lambda: None)):
            updater = net.EveusUpdater(TEST_HOST, "", "", SimpleNamespace(loop=None, is_stopping=False), model="16A")
            await updater.async_refresh()
            await updater.async_maybe_fetch_init_firmware()
            assert updater.write_profile_pending
            stop = await updater.send_command("evseEnabled", 1)
            return stop, updater.last_command_refusal

    stop, reason = asyncio.run(run())
    assert stop is False and sent == []
    assert reason is not None and "not identified" in reason
