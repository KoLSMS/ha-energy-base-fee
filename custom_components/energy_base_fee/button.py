"""Buttons to preview and write historic base fee costs."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import BaseFeeConfigEntry, BaseFeeManager
from .const import DOMAIN


def device_info(entry: BaseFeeConfigEntry) -> DeviceInfo:
    """Return the virtual device shared by all entities of one entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Energy Base Fee",
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BaseFeeConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the preview and write buttons."""
    async_add_entities(
        [
            BaseFeePreviewButton(entry),
            BaseFeeWriteButton(entry),
        ]
    )


class _BaseFeeButton(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, entry: BaseFeeConfigEntry) -> None:
        self._manager: BaseFeeManager = entry.runtime_data
        self._attr_device_info = device_info(entry)


class BaseFeePreviewButton(_BaseFeeButton):
    """Calculate a dry-run preview without modifying the database."""

    _attr_translation_key = "calculate_preview"
    _attr_icon = "mdi:calculator-variant-outline"

    def __init__(self, entry: BaseFeeConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_preview"

    async def async_press(self) -> None:
        await self._manager.async_run(dry_run=True)


class BaseFeeWriteButton(_BaseFeeButton):
    """Write the calculated historic base fees into the recorder database."""

    _attr_translation_key = "write_costs"
    _attr_icon = "mdi:database-import"

    def __init__(self, entry: BaseFeeConfigEntry) -> None:
        super().__init__(entry)
        self._attr_unique_id = f"{entry.entry_id}_write"

    async def async_press(self) -> None:
        await self._manager.async_run(dry_run=False)
