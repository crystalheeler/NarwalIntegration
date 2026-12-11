"""Fork addition: button entities (see lp_entities.py)."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NarwalConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NarwalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the fork's buttons."""
    coordinator = entry.runtime_data
    if getattr(coordinator, "lp_enabled", False) is not True:
        return
    from .lp_entities import lp_buttons

    async_add_entities(lp_buttons(coordinator))
