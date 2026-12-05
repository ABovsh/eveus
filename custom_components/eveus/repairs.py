"""Repair flows for Eveus."""
from __future__ import annotations

from typing import Any

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .config_flow import (
    migrate_device_identifiers,
    title_after_edit,
    _flow_error,
    _merge_entry_data,
    build_user_data_schema,
    validate_input,
)
from .const import CONF_SCHEME, CONF_SOC_MODE, DEFAULT_SCHEME, DOMAIN, get_soc_mode



class _AlreadyConfigured(Exception):
    """Sentinel raised when repair would collide with another entry's unique_id."""


class InvalidConfigRepairFlow(RepairsFlow):
    """Repair invalid stored Eveus setup data."""

    def __init__(
        self,
        hass: HomeAssistant,
        issue_id: str,
        entry_id: str | None,
    ) -> None:
        """Initialize the repair flow."""
        self.hass = hass
        self._issue_id = issue_id
        self._entry_id = entry_id

    def _get_entry(self):
        """Return the config entry being repaired, if it still exists."""
        if not self._entry_id:
            return None
        return self.hass.config_entries.async_get_entry(self._entry_id)

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> data_entry_flow.FlowResult:
        """Start the repair flow."""
        return await self.async_step_confirm(user_input)

    async def async_step_confirm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> data_entry_flow.FlowResult:
        """Collect valid charger setup details and reload the entry."""
        entry = self._get_entry()
        if entry is None:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return self.async_abort(reason="entry_missing")

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                # The form infers the scheme from a typed prefix. A bare host
                # must keep the entry's stored transport (same seeding as the
                # reconfigure flow), before the first credentialed request.
                repair_input = {
                    CONF_SCHEME: entry.data.get(CONF_SCHEME, DEFAULT_SCHEME),
                    **user_input,
                }
                info = await validate_input(self.hass, repair_input)
                entry_data = _merge_entry_data(entry.data, info["data"])
                # Repair edits connection details only; its form omits the SOC
                # chooser, so re-assert the stored mode (normalize defaults an
                # absent soc_mode to advanced) rather than half-enabling Advanced.
                entry_data[CONF_SOC_MODE] = get_soc_mode(entry)

                new_unique_id = entry_data[CONF_HOST]
                if getattr(entry, "unique_id", None) != new_unique_id:
                    for other in self.hass.config_entries.async_entries(DOMAIN):
                        if other.entry_id != entry.entry_id and other.unique_id == new_unique_id:
                            errors["base"] = "already_configured"
                            raise _AlreadyConfigured()

                old_host = entry.data.get(CONF_HOST)
                new_host = entry_data[CONF_HOST]
                if old_host and old_host != new_host:
                    # Keep the device (area, custom name, dashboard references)
                    # attached to the charger at its new address — same
                    # migration the reconfigure flow performs.
                    migrate_device_identifiers(self.hass, entry, old_host, new_host)

                self.hass.config_entries.async_update_entry(
                    entry,
                    data=entry_data,
                    title=title_after_edit(entry, info["title"]),
                    unique_id=new_unique_id,
                )
                # Reload BEFORE clearing the issue: if the reload fails the repair
                # notice must survive so the user can retry, rather than vanishing
                # behind a generic "unknown" error. async_reload can also return
                # False WITHOUT raising (unload/setup returned false), so check the
                # boolean result too — not just exceptions.
                reload_ok = await self.hass.config_entries.async_reload(entry.entry_id)
                if reload_ok is False:
                    errors["base"] = "unknown"
                else:
                    ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
                    return self.async_create_entry(title="", data={})

            except _AlreadyConfigured:
                pass
            except Exception as err:
                # The repair form states no error detail, so only the key is used.
                errors["base"], _placeholders = _flow_error(err, "repair")

        return self.async_show_form(
            step_id="confirm",
            data_schema=build_user_data_schema(entry.data, include_soc_mode=False),
            errors=errors,
        )


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create a repair flow for a fixable Eveus issue."""
    entry_id = str(data["entry_id"]) if data and data.get("entry_id") else None
    return InvalidConfigRepairFlow(hass, issue_id, entry_id)
