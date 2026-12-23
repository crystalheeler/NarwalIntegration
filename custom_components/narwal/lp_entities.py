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
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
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
    return [LpReadSettingsButton(coordinator), *part_reset_buttons(coordinator)]


# ------------------------------------------------------------ app settings
# Writable app settings (lp7). State comes from the Robot settings read;
# changes go to the robot with config/set and are confirmed by reading back.

_SETTING_SWITCHES: dict[str, tuple[str, str]] = {
    "do_not_disturb": ("Do Not Disturb", "mdi:minus-circle-outline"),
    "child_lock": ("Child lock", "mdi:lock-outline"),
    "no_stairs": ("No stairs", "mdi:stairs-box"),
    "pet_friendly_mode": ("Pet-friendly mode", "mdi:paw"),
    "auto_empty": ("Auto-empty", "mdi:delete-empty-outline"),
    "dust_bin_bag_disinfection": ("Dust bin/bag disinfection", "mdi:shield-sun-outline"),
    "hot_water_mop_wash": ("Hot water mop wash", "mdi:water-thermometer-outline"),
    "intensive_large_soiled_areas": ("Intensive large soiled areas", "mdi:texture-box"),
    "voice_assistant": ("Navo voice assistant", "mdi:account-voice"),
    "auto_power_off": ("Auto power-off", "mdi:power-sleep"),
    "intensive_corner_cleaning": ("Intensive corner cleaning", "mdi:vector-square"),
    "prioritize_carpet": ("Prioritize carpet", "mdi:rug"),
    "carpet_focus": ("CarpetFocus", "mdi:rug"),
}
_SETTING_SELECTS: dict[str, tuple[str, str]] = {
    "mop_drying_intensity": ("Mop drying", "mdi:weather-windy"),
    "rewash_area": ("Rewash every", "mdi:texture"),
    "rewash_strategy": ("Rewash strategy", "mdi:sync"),
    "new_carpet_mode": ("New carpet", "mdi:rug"),
    "dock_button_mode": ("Dock button mode", "mdi:gesture-tap-button"),
    "auto_empty_frequency": ("Auto-empty frequency", "mdi:timer-sync-outline"),
    "auto_empty_level": ("Auto-empty level", "mdi:volume-medium"),
    "obstacle_avoidance": ("Obstacle avoidance", "mdi:wall-sconce-round-outline"),
    "freo_remop_limit": ("Freo Mind re-mop limit", "mdi:repeat"),
    "freo_coverage": ("Freo Mind coverage", "mdi:select-all"),
    "freo_suction": ("Freo Mind suction", "mdi:fan"),
    "freo_mop_humidity": ("Freo Mind mop humidity", "mdi:water-percent"),
}


class _SettingEntity(_LpEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: Any, name: str, label: str, icon: str) -> None:
        super().__init__(coordinator, f"setting_{name}", label, icon)
        self.setting = name

    @property
    def available(self) -> bool:
        return self.setting in self.runtime.settings_reader.decoded

    @property
    def raw_value(self) -> Any:
        return self.runtime.settings_reader.decoded.get(self.setting)


class LpSettingSwitch(_SettingEntity, SwitchEntity):
    @property
    def is_on(self) -> bool | None:
        value = self.raw_value
        return None if value is None else value == "on"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.runtime.async_set_setting(self.setting, "on")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.runtime.async_set_setting(self.setting, "off")


class LpSettingSelect(_SettingEntity, SelectEntity):
    def __init__(self, coordinator: Any, name: str, label: str, icon: str) -> None:
        from .lp_settings import options_for

        super().__init__(coordinator, name, label, icon)
        self._attr_translation_key = f"lp_{name}"  # option labels (lp8)
        if name == "rewash_strategy":
            self._attr_options = ["by_area", "smart_zone"]
        else:
            self._attr_options = options_for(name)

    @property
    def current_option(self) -> str | None:
        value = self.raw_value
        return value if value in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        await self.runtime.async_set_setting(self.setting, option)


class LpVolumeNumber(_SettingEntity, NumberEntity):
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.SLIDER
    _attr_native_unit_of_measurement = "%"

    def __init__(self, coordinator: Any) -> None:
        super().__init__(coordinator, "voice_volume", "Voice volume", "mdi:volume-high")

    @property
    def native_value(self) -> float | None:
        value = self.raw_value
        return float(value) if isinstance(value, (int, float)) else None

    async def async_set_native_value(self, value: float) -> None:
        await self.runtime.async_set_setting("voice_volume", int(value))


class LpDndTime(_SettingEntity, TimeEntity):
    def __init__(self, coordinator: Any, which: str) -> None:
        label = "Do Not Disturb start" if which == "start" else "Do Not Disturb end"
        super().__init__(coordinator, f"do_not_disturb_{which}", label, "mdi:clock-outline")

    @property
    def available(self) -> bool:
        return "do_not_disturb" in self.runtime.settings_reader.decoded

    @property
    def native_value(self) -> dt_time | None:
        flat = self.runtime.settings_reader.last or {}
        key = "4.2" if self.setting.endswith("start") else "4.3"
        secs = flat.get("config/get.data.2." + key)
        try:
            secs = int(secs)
        except (TypeError, ValueError):
            return None
        return dt_time(secs // 3600 % 24, secs // 60 % 60)

    async def async_set_value(self, value: dt_time) -> None:
        await self.runtime.async_set_setting(self.setting, value.strftime("%H:%M"))


def setting_switches(coordinator: Any) -> list[Entity]:
    return [LpSettingSwitch(coordinator, n, *v) for n, v in _SETTING_SWITCHES.items()]


def setting_selects(coordinator: Any) -> list[Entity]:
    return [LpSettingSelect(coordinator, n, *v) for n, v in _SETTING_SELECTS.items()]


def setting_numbers(coordinator: Any) -> list[Entity]:
    return [LpVolumeNumber(coordinator)]


def setting_times(coordinator: Any) -> list[Entity]:
    return [LpDndTime(coordinator, "start"), LpDndTime(coordinator, "end")]


# ------------------------------------------------------------ part resets
# consumable/reset_consumable_info, payload mirrors get_consumable_info:
# {1: {1: packed maintain ids, 2: packed replace ids}}. The robot only keeps
# "needs attention" flags; the hour counters shown in the app live in
# Narwal's cloud, so these buttons clear the robot's flag, not the app timer.

PART_RESETS: dict[str, tuple[str, int, int, str]] = {
    # key: (label, list 1=maintain / 2=replace, item id, icon)
    "dust_box": ("Reset part: dust box", 1, 1, "mdi:delete-outline"),
    "wash_ribs": ("Reset part: wash ribs", 1, 4, "mdi:water-sync"),
    "universal_wheel": ("Reset part: universal wheel", 1, 6, "mdi:tire"),
    "cliff_sensor": ("Reset part: cliff sensor", 1, 7, "mdi:eye-outline"),
    "side_distance_sensor": ("Reset part: side distance sensor", 1, 8, "mdi:eye-outline"),
    "dust_filter": ("Reset part: dust filter", 2, 1, "mdi:air-filter"),
    "mop": ("Reset part: mop", 2, 2, "mdi:spray-bottle"),
    "side_brush": ("Reset part: side brush", 2, 3, "mdi:broom"),
    "clear_water_filter": ("Reset part: clear-water filter", 2, 4, "mdi:filter-outline"),
    "roller_brush": ("Reset part: roller brush", 2, 5, "mdi:broom"),
    "dust_bag": ("Reset part: dust bag", 2, 8, "mdi:sack"),
}


def part_reset_payload(part: str) -> dict[str, Any]:
    _label, which, item, _icon = PART_RESETS[part]
    return {1: {which: f"hex:{item:02x}"}}


class LpPartResetButton(_LpEntity, ButtonEntity):
    """Tell the robot a part was cleaned or replaced."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: Any, part: str) -> None:
        label, _w, _i, icon = PART_RESETS[part]
        super().__init__(coordinator, f"reset_part_{part}", label, icon)
        self.coordinator = coordinator
        self.part = part

    async def async_press(self) -> None:
        await self.runtime.async_reset_part(self.part)


def part_reset_buttons(coordinator: Any) -> list[Entity]:
    return [LpPartResetButton(coordinator, p) for p in PART_RESETS]
