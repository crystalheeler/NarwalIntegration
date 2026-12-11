"""Fork addition: entities for the schedules and the cleaning history.

They replace the old hand-made helpers one for one:

* automation.narwal_schedule_N       -> switch.<robot>_schedule_N
* input_datetime.narwal_schedule_N_time -> time.<robot>_schedule_N_time
* input_select.narwal_schedule_N_days   -> select.<robot>_schedule_N_days
* input_select.narwal_schedule_N_mode   -> select.<robot>_schedule_N_mode
* input_text.narwal_schedule_N_rooms    -> text.<robot>_schedule_N_rooms
* input_text.narwal_history_N           -> sensor.<robot>_history_N
"""

from __future__ import annotations

from datetime import time as dt_time
from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.text import TextEntity, TextMode
from homeassistant.components.time import TimeEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .entity import narwal_robot_device_info
from .lp_runtime import (
    DAYS_OPTIONS,
    HISTORY_COUNT,
    MODE_OPTIONS,
    ROOMS_PATTERN,
    SCHEDULE_COUNT,
    LpRuntime,
    signal_update,
)


class _LpEntity(Entity):
    """Always-available entity backed by the fork's stored state."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator: Any, unique_suffix: str, name: str, icon: str) -> None:
        self.runtime: LpRuntime = coordinator.lp
        self._attr_device_info = narwal_robot_device_info(coordinator)
        self._attr_unique_id = f"{self.runtime.device_id}_lp_{unique_suffix}"
        self._attr_name = name
        self._attr_icon = icon

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_update(self.runtime.entry.entry_id),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()


class _ScheduleEntity(_LpEntity):
    def __init__(self, coordinator: Any, number: int, key: str, name: str, icon: str) -> None:
        suffix = f"schedule_{number}" + (f"_{key}" if key else "")
        super().__init__(coordinator, suffix, name, icon)
        self.index = number - 1
        self.key = key

    @property
    def schedule(self) -> dict[str, Any]:
        return self.runtime.data["schedules"][self.index]

    def _set(self, key: str, value: Any) -> None:
        self.schedule[key] = value
        self.runtime.async_changed()


class LpScheduleSwitch(_ScheduleEntity, SwitchEntity):
    """Schedule N enabled (was automation.narwal_schedule_N)."""

    def __init__(self, coordinator: Any, number: int) -> None:
        super().__init__(coordinator, number, "", f"Schedule {number}", "mdi:calendar-clock")

    @property
    def is_on(self) -> bool:
        return bool(self.schedule.get("enabled"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._set("enabled", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._set("enabled", False)


class LpScheduleTime(_ScheduleEntity, TimeEntity):
    """Schedule N start time."""

    def __init__(self, coordinator: Any, number: int) -> None:
        super().__init__(coordinator, number, "time", f"Schedule {number} time", "mdi:clock-outline")

    @property
    def native_value(self) -> dt_time | None:
        try:
            return dt_time.fromisoformat(str(self.schedule.get("time", "")))
        except ValueError:
            return None

    async def async_set_value(self, value: dt_time) -> None:
        self._set("time", value.strftime("%H:%M:%S"))


class LpScheduleSelect(_ScheduleEntity, SelectEntity):
    """Schedule N days or mode."""

    def __init__(self, coordinator: Any, number: int, key: str) -> None:
        if key == "days":
            name, icon, options = f"Schedule {number} days", "mdi:calendar-repeat", DAYS_OPTIONS
        else:
            name, icon, options = f"Schedule {number} mode", "mdi:robot-vacuum", MODE_OPTIONS
        super().__init__(coordinator, number, key, name, icon)
        self._attr_options = list(options)

    @property
    def current_option(self) -> str | None:
        value = self.schedule.get(self.key)
        return value if value in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        self._set(self.key, option)


class LpScheduleRooms(_ScheduleEntity, TextEntity):
    """Schedule N rooms: room ids in order, or all."""

    _attr_mode = TextMode.TEXT
    _attr_native_min = 0
    _attr_native_max = 60
    _attr_pattern = ROOMS_PATTERN

    def __init__(self, coordinator: Any, number: int) -> None:
        super().__init__(coordinator, number, "rooms", f"Schedule {number} rooms", "mdi:floor-plan")

    @property
    def native_value(self) -> str | None:
        return str(self.schedule.get("rooms", ""))

    async def async_set_value(self, value: str) -> None:
        self._set("rooms", value)


class LpHistorySensor(_LpEntity, SensorEntity):
    """History slot N (1 = newest): start|end|rooms|mode|result|ft2|secs|png."""

    def __init__(self, coordinator: Any, number: int) -> None:
        super().__init__(coordinator, f"history_{number}", f"History {number}", "mdi:history")
        self.index = number - 1

    @property
    def native_value(self) -> str:
        return str(self.runtime.data["history"][self.index])[:255]


def schedule_switches(coordinator: Any) -> list[Entity]:
    return [LpScheduleSwitch(coordinator, n) for n in range(1, SCHEDULE_COUNT + 1)]


def schedule_times(coordinator: Any) -> list[Entity]:
    return [LpScheduleTime(coordinator, n) for n in range(1, SCHEDULE_COUNT + 1)]


def schedule_selects(coordinator: Any) -> list[Entity]:
    return [
        LpScheduleSelect(coordinator, n, key)
        for n in range(1, SCHEDULE_COUNT + 1)
        for key in ("days", "mode")
    ]


def schedule_texts(coordinator: Any) -> list[Entity]:
    return [LpScheduleRooms(coordinator, n) for n in range(1, SCHEDULE_COUNT + 1)]


def history_sensors(coordinator: Any) -> list[Entity]:
    return [LpHistorySensor(coordinator, n) for n in range(1, HISTORY_COUNT + 1)]


class LpReadSettingsButton(_LpEntity, ButtonEntity):
    """Ask the robot for its settings, save them and show what changed."""

    def __init__(self, coordinator: Any) -> None:
        super().__init__(
            coordinator, "read_settings", "Read robot settings", "mdi:file-compare"
        )

    async def async_press(self) -> None:
        await self.runtime.async_read_settings()


class LpRobotSettingsSensor(_LpEntity, SensorEntity):
    """The robot's app settings, decoded (see lp_settings.SETTINGS_MAP).

    State: number of settings known; attributes: one per setting plus the
    time of the last read. Refreshed every 30 min while docked and by the
    Read robot settings button.
    """

    def __init__(self, coordinator: Any) -> None:
        super().__init__(coordinator, "robot_settings", "Robot settings", "mdi:cog-outline")

    @property
    def native_value(self) -> int | None:
        decoded = self.runtime.settings_reader.decoded
        return len(decoded) if decoded else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        reader = self.runtime.settings_reader
        attrs: dict[str, Any] = dict(reader.decoded)
        attrs["last_read"] = reader.last_time
        if reader.failed:
            attrs["last_read_no_answer"] = list(reader.failed)
        return attrs


def settings_sensors(coordinator: Any) -> list[Entity]:
    return [LpRobotSettingsSensor(coordinator)]


def lp_buttons(coordinator: Any) -> list[Entity]:
    return [LpReadSettingsButton(coordinator)]
