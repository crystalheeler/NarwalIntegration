"""Fork addition: time entities for the schedules (see lp_entities.py)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NarwalConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NarwalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the schedule time entities."""
    from .lp_entities import schedule_times, setting_times

    async_add_entities(schedule_times(entry.runtime_data))
    async_add_entities(setting_times(entry.runtime_data))
