"""Fork addition (crystalheeler local patches): schedules, cleaning history,
the dashboard clean service and the self-installing Vacuum dashboard.

Everything here replaces what used to be hand-made Home Assistant helpers,
automations and a script, so a fresh install gets the same dashboard:

* two schedules (enabled, time, days, mode, rooms) checked every minute,
* a cleaning history of the last 8 cleans (same pipe-separated record the
  History page reads, plus a map snapshot in /config/www/narwal_history),
* ``narwal.clean_rooms_dashboard``: clean rooms with the dashboard's settings,
* ``narwal.rebuild_dashboard``: rebuild the Vacuum dashboard from the template.

State lives in a Store per config entry. On the first start the values are
copied once from the old helpers (input_text.narwal_* etc.) when they exist.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from homeassistant.const import (
    EVENT_HOMEASSISTANT_STARTED,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, HomeAssistant, ServiceCall, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
SCHEDULE_COUNT = 2
HISTORY_COUNT = 8
DAYS_OPTIONS = ["Everyday", "Weekdays", "Weekends"]
MODE_OPTIONS = ["Vacuum", "Mop", "Vacuum and mop", "Vacuum then mop"]
ROOMS_PATTERN = r"^(all|[0-9]+( *, *[0-9]+)*)$"
SNAPSHOT_DELAY = 20
SERVICE_CLEAN_ROOMS_DASHBOARD = "clean_rooms_dashboard"
SERVICE_REBUILD_DASHBOARD = "rebuild_dashboard"
SERVICE_READ_ROBOT_SETTINGS = "read_robot_settings"
SETTINGS_INTERVAL = timedelta(minutes=30)
SERVICE_SEND_RAW_COMMAND = "send_raw_command"
RUN_KEYS = ("rooms", "start", "status", "mode", "area")
# Fallback names, used only when the robot has not sent its map yet.
FALLBACK_ROOM_COUNT = 11


def signal_update(entry_id: str) -> str:
    """Dispatcher signal sent whenever the stored state changes."""
    return f"{DOMAIN}_lp_update_{entry_id}"


def _default_data() -> dict[str, Any]:
    return {
        "schedules": [
            {
                "enabled": False,
                "time": "09:00:00",
                "days": "Everyday",
                "mode": "Vacuum and mop",
                "rooms": "all",
            }
            for _ in range(SCHEDULE_COUNT)
        ],
        "history": [""] * HISTORY_COUNT,
        "run": {key: "" for key in RUN_KEYS},
        "migrated_from_helpers": False,
        "dashboard_installed": False,
    }


def _usable(state: Any) -> str | None:
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return None
    return state.state


def _truncate(text: str, length: int) -> str:
    """Approximate Jinja's truncate(length): cut at a word, add '...'."""
    if len(text) <= length:
        return text
    cut = text[: length - 3]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut + "..."


class LpRuntime:
    """Schedules + history + dashboard for one Narwal config entry."""

    def __init__(self, hass: HomeAssistant, entry: Any, coordinator: Any) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.device_id: str = entry.data["device_id"]
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}_lp.{entry.entry_id}"
        )
        self.data: dict[str, Any] = _default_data()
        self._unsubs: list[Any] = []
        self._last_fired: dict[int, str] = {}
        self._pending_end: Any = None
        self._migrate_enabled = False
        from .lp_settings import SettingsReader

        self.settings_reader = SettingsReader(hass, coordinator)
        self._settings_lock = asyncio.Lock()

    # ---------------------------------------------------------------- settings
    async def async_read_settings(
        self, label: str = "", manual: bool = True
    ) -> dict[str, Any]:
        """Read the robot's settings blocks and notify what changed."""
        if self._settings_lock.locked() and not manual:
            return {}
        async with self._settings_lock:
            result = await self.settings_reader.async_read(label, save=manual)
        self.async_changed(save=False)
        changes = result["changes"]
        if manual and self.settings_reader.last is not None and result["values"]:
            first = len(changes) == 0 and not getattr(self, "_settings_read_once", False)
            if first:
                body = (
                    f"First read saved ({result['values']} values). Change one setting "
                    "in the app, then press Read robot settings again."
                )
            elif changes:
                body = "Changed since the last read:\n" + "\n".join(
                    f"- {c}" for c in changes[:40]
                )
            else:
                body = "No change since the last read."
            if result.get("failed"):
                body += "\n\nNo answer this time from: " + ", ".join(result["failed"])
            self._settings_read_once = True
            from homeassistant.components import persistent_notification

            persistent_notification.async_create(
                self.hass,
                body + f"\n\nSaved to /config/narwal_settings/{result['time']}.json",
                title=f"Narwal settings read {result['time']}"
                + (f" ({label})" if label else ""),
                notification_id=f"{DOMAIN}_lp_settings",
            )
        return result

    async def async_set_setting(self, name: str, value: Any) -> None:
        """Write one app setting to the robot and confirm it by reading back."""
        from homeassistant.exceptions import HomeAssistantError

        async with self._settings_lock:
            try:
                await self.settings_reader.async_write(name, value)
            except ValueError as err:
                raise HomeAssistantError(str(err)) from err
            await asyncio.sleep(1.5)
            await self.settings_reader.async_read(f"set {name}", save=False)
        self.async_changed(save=False)
        now = self.settings_reader.decoded.get(name)
        if name == "voice_volume":
            ok = now == int(value)
        elif name in ("do_not_disturb_start", "do_not_disturb_end"):
            ok = True
        else:
            ok = now == value
        if not ok:
            raise HomeAssistantError(
                f"The robot did not apply {name} = {value} (it reports {now})"
            )

    async def async_reset_part(self, part: str) -> None:
        """Send consumable/reset_consumable_info for one part, then re-read the flags."""
        from homeassistant.exceptions import HomeAssistantError

        from .lp_entities import part_reset_payload
        from .lp_raw import async_send_raw

        client = self.coordinator.client
        async with self._settings_lock:
            result = await async_send_raw(
                client, "consumable/reset_consumable_info", part_reset_payload(part), None
            )
            _LOGGER.info("LP PART RESET %s -> %s", part, result)
            if result["result"] != 1:
                raise HomeAssistantError(
                    f"The robot refused the {part} reset (result {result['result']})"
                )
            try:
                await client.get_consumable_info()
            except Exception as err:  # noqa: BLE001 - flags refresh on next poll
                _LOGGER.warning("consumable re-read after reset failed: %r", err)
        try:
            self.coordinator.async_update_listeners()
        except Exception:  # noqa: BLE001
            pass

    # ----------------------------------------------------------------- storage
    async def async_load(self) -> None:
        stored = await self._store.async_load()
        if stored:
            data = _default_data()
            data.update(stored)
            # Keep the list lengths stable whatever was stored.
            data["schedules"] = (data["schedules"] + _default_data()["schedules"])[
                :SCHEDULE_COUNT
            ]
            data["history"] = (list(data["history"]) + [""] * HISTORY_COUNT)[
                :HISTORY_COUNT
            ]
            self.data = data
        if not self.data.get("migrated_from_helpers"):
            self._migrate_from_helpers()
            self.data["migrated_from_helpers"] = True
            await self._store.async_save(self.data)

    def _migrate_from_helpers(self) -> None:
        """Copy values from the old hand-made helpers, once, when they exist."""
        states = self.hass.states
        copied = []
        for n in range(1, SCHEDULE_COUNT + 1):
            sched = self.data["schedules"][n - 1]
            for key, entity_id in (
                ("time", f"input_datetime.narwal_schedule_{n}_time"),
                ("days", f"input_select.narwal_schedule_{n}_days"),
                ("mode", f"input_select.narwal_schedule_{n}_mode"),
                ("rooms", f"input_text.narwal_schedule_{n}_rooms"),
            ):
                value = _usable(states.get(entity_id))
                if value is not None:
                    sched[key] = value
                    copied.append(entity_id)
            # Automations load after integrations at HA start, so their on/off
            # state is copied once HA has started (_async_migrate_enabled).
        for n in range(1, HISTORY_COUNT + 1):
            value = _usable(states.get(f"input_text.narwal_history_{n}"))
            if value is not None:
                self.data["history"][n - 1] = value
                copied.append(f"input_text.narwal_history_{n}")
        for key in RUN_KEYS:
            value = _usable(states.get(f"input_text.narwal_run_{key}"))
            if value is not None:
                self.data["run"][key] = value
        self._migrate_enabled = bool(copied)
        if copied:
            _LOGGER.info(
                "Narwal fork: copied schedules/history from %d old helpers: %s",
                len(copied),
                ", ".join(copied),
            )
        else:
            _LOGGER.debug("Narwal fork: no old helpers to migrate")

    @callback
    def async_changed(self, save: bool = True) -> None:
        """Persist and tell the entities."""
        if save:
            self._store.async_delay_save(lambda: self.data, 1)
        async_dispatcher_send(self.hass, signal_update(self.entry.entry_id))

    # ---------------------------------------------------------------- entities
    def entity_id(self, domain: str, unique_suffix: str, default: str) -> str:
        """Resolve one of this robot's entity ids by unique id."""
        registry = er.async_get(self.hass)
        unique_id = (
            self.device_id if unique_suffix == "" else f"{self.device_id}_{unique_suffix}"
        )
        return registry.async_get_entity_id(domain, DOMAIN, unique_id) or default

    @property
    def vacuum_entity_id(self) -> str:
        return self.entity_id("vacuum", "", "vacuum.narwal_flow_vacuum")

    def _state(self, domain: str, suffix: str, default: str) -> str:
        """Entity state, or "" when missing, unknown or unavailable.

        The Clean page's water and scrub selects go unavailable in Vacuum mode;
        an empty value is then left out of the clean_rooms call.
        """
        state = self.hass.states.get(self.entity_id(domain, suffix, default))
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return ""
        return state.state

    # ------------------------------------------------------------------- rooms
    def room_names(self) -> dict[int, str]:
        state = getattr(self.coordinator.client, "state", None)
        map_data = getattr(state, "map_data", None)
        rooms = getattr(map_data, "rooms", None) or []
        names = {
            room.room_id: room.display_name for room in rooms if room.room_id > 0
        }
        return dict(sorted(names.items()))

    def all_room_ids(self) -> list[int]:
        names = self.room_names()
        return list(names) if names else list(range(1, FALLBACK_ROOM_COUNT + 1))

    def parse_rooms(self, raw: Any) -> list[int]:
        if raw is None:
            return self.all_room_ids()
        if isinstance(raw, str):
            text = raw.strip().lower()
            if text in ("", "all", STATE_UNKNOWN, STATE_UNAVAILABLE):
                return self.all_room_ids()
            raw = text.split(",")
        if not isinstance(raw, (list, tuple)):
            raw = [raw]
        if any(str(r).strip().lower() == "all" for r in raw):
            return self.all_room_ids()
        ids: list[int] = []
        for item in raw:
            try:
                value = int(str(item).strip())
            except ValueError:
                continue
            if value > 0:
                ids.append(value)
        return ids

    # ------------------------------------------------------------------- clean
    async def async_clean(self, rooms: Any, mode_label: str | None = None) -> None:
        """Clean rooms with the Clean page settings (old script.narwal_clean_rooms)."""
        ids = self.parse_rooms(rooms)
        mode = mode_label or self._state("select", "mode", "select.narwal_flow_mode")
        try:
            passes = int(float(self._state("select", "passes", "select.narwal_flow_passes")))
        except ValueError:
            passes = 1
        data: dict[str, Any] = {
            "rooms": ids,
            "mode": slugify(mode),
            "suction": slugify(
                self._state("select", "runtime_suction", "select.narwal_flow_suction")
            ),
            "water": slugify(
                self._state("select", "runtime_water", "select.narwal_flow_water")
            ),
            "mop_strength": slugify(
                self._state("select", "scrub", "select.narwal_flow_scrub")
            ),
            "passes": passes,
        }
        route = slugify(self._state("select", "route", "select.narwal_flow_route"))
        if route:
            data["route"] = route
        data = {k: v for k, v in data.items() if v not in ("", None)}
        _LOGGER.info("Narwal fork: dashboard clean %s", data)
        await self.hass.services.async_call(
            DOMAIN,
            "clean_rooms",
            data,
            blocking=True,
            target={"entity_id": self.vacuum_entity_id},
        )

    # --------------------------------------------------------------- scheduler
    @callback
    def _async_minute(self, now: datetime) -> None:
        local = dt_util.as_local(now)
        hhmm = local.strftime("%H:%M")
        weekday = local.weekday()
        for index, sched in enumerate(self.data["schedules"]):
            if not sched.get("enabled"):
                continue
            if str(sched.get("time", ""))[:5] != hhmm:
                continue
            days = sched.get("days")
            if not (
                days == "Everyday"
                or (days == "Weekdays" and weekday < 5)
                or (days == "Weekends" and weekday >= 5)
            ):
                continue
            stamp = local.strftime("%Y-%m-%d %H:%M")
            if self._last_fired.get(index) == stamp:
                continue
            self._last_fired[index] = stamp
            _LOGGER.info("Narwal fork: schedule %d fires (%s)", index + 1, sched)
            self.hass.async_create_task(
                self._async_run_schedule(index, sched), eager_start=False
            )

    async def _async_run_schedule(self, index: int, sched: dict[str, Any]) -> None:
        try:
            await self.async_clean(sched.get("rooms", "all"), sched.get("mode"))
        except Exception as err:  # noqa: BLE001 - log and keep the scheduler alive
            _LOGGER.error("Narwal fork: schedule %d failed: %s", index + 1, err)

    # ---------------------------------------------------------------- recorder
    def _set_run(self, key: str, value: str) -> None:
        self.data["run"][key] = value

    @callback
    def _async_call_service(self, event: Event) -> None:
        if event.data.get("domain") != DOMAIN or event.data.get("service") != "clean_rooms":
            return
        sd = event.data.get("service_data") or {}
        ids = sd.get("rooms", [])
        if isinstance(ids, str):
            ids = [ids]
        names = self.room_names()
        total = len(names) or FALLBACK_ROOM_COUNT
        if sd.get("all_rooms") or len(ids) >= total:
            rooms = "Whole house"
        else:
            labels = []
            for item in ids:
                try:
                    key = int(item)
                except (TypeError, ValueError):
                    key = 0
                labels.append(names.get(key, str(item)))
            rooms = ", ".join(labels)[:180]
        self._set_run("rooms", rooms)
        mode = str(sd.get("mode", "vacuum_and_mop")).replace("_", " ")
        self._set_run("mode", mode[:1].upper() + mode[1:].lower())
        self.async_changed()

    @callback
    def _async_vacuum_changed(self, event: Event) -> None:
        new = event.data.get("new_state")
        old = event.data.get("old_state")
        if new is None or old is None:
            return
        if new.state == "cleaning" and old.state not in ("cleaning", "paused", "returning"):
            self._async_start()
        elif new.state == "docked" and old.state not in (
            "docked",
            STATE_UNKNOWN,
            STATE_UNAVAILABLE,
        ):
            if self.data["run"].get("start"):
                if self._pending_end is not None:
                    self._pending_end()
                self._pending_end = async_call_later(
                    self.hass, SNAPSHOT_DELAY, self._async_end_later
                )

    @callback
    def _async_start(self) -> None:
        run = self.data["run"]
        if run.get("rooms") in ("", STATE_UNKNOWN, None):
            run["rooms"] = "Whole house"
        if run.get("mode") in ("", STATE_UNKNOWN, None):
            run["mode"] = self._state("select", "mode", "select.narwal_flow_mode")
        run["start"] = dt_util.now().isoformat()
        run["status"] = "ok"
        run["area"] = ""
        _LOGGER.debug("Narwal fork: clean started %s", run)
        self.async_changed()

    @callback
    def _async_error_changed(self, event: Event) -> None:
        new = event.data.get("new_state")
        if new is None or new.state != "on" or not self.data["run"].get("start"):
            return
        detail = new.attributes.get("detail")
        if not detail:
            codes = new.attributes.get("codes") or []
            detail = "code " + ",".join(str(c) for c in codes)
        self._set_run("status", _truncate(str(detail), 60))
        self.async_changed()

    @callback
    def _async_area_changed(self, event: Event) -> None:
        new = event.data.get("new_state")
        if new is None or not self.data["run"].get("start"):
            return
        try:
            value = float(new.state)
        except ValueError:
            return
        if value > 0:
            self._set_run("area", new.state)
            self.async_changed()

    async def _async_end_later(self, _now: Any) -> None:
        self._pending_end = None
        run = dict(self.data["run"])
        if not run.get("start"):
            return
        try:
            start = dt_util.parse_datetime(run["start"])
        except ValueError:
            start = None
        if start is None:
            _LOGGER.warning("Narwal fork: bad run start %r, history skipped", run["start"])
        else:
            await self._async_snapshot(start)
            record = self._history_record(start, run)
            history = self.data["history"]
            self.data["history"] = [record] + history[: HISTORY_COUNT - 1]
            _LOGGER.info("Narwal fork: history record %s", record)
        for key in RUN_KEYS:
            self.data["run"][key] = ""
        self.async_changed()

    def _history_record(self, start: datetime, run: dict[str, str]) -> str:
        end = dt_util.now()
        dur = int((end - start).total_seconds())
        status = run.get("status") or ""
        last = self._state("sensor", "last_clean_result", "sensor.narwal_flow_last_clean_result")
        if status not in ("ok", ""):
            res = "error:" + status
        elif last == "normal_end" or last.startswith("normal_end"):
            res = "done"
        elif "user_force_end" in last or last == "recall_end" or dur < 120:
            res = "ended"
        elif last in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
            res = "done"
        else:
            res = "error:" + last.replace("_", " ")
        try:
            area = float(run.get("area") or 0)
        except ValueError:
            area = 0.0
        if area == 0:
            try:
                area = float(
                    self._state("sensor", "cleaning_area", "sensor.narwal_flow_cleaning_area")
                )
            except ValueError:
                area = 0.0
        area_ft2 = round(area * 10.764, 1)
        stamp = int(start.timestamp())
        return (
            f"{start.isoformat()}|{dt_util.as_local(end).strftime('%H:%M')}|"
            f"{run.get('rooms', '')}|{run.get('mode', '')}|{res}|{area_ft2}|{dur}|{stamp}.png"
        )

    async def _async_snapshot(self, start: datetime) -> None:
        """Save the map as /config/www/narwal_history/<start>.png."""
        from homeassistant.components.camera import async_get_image

        camera_id = self.entity_id("camera", "map", "camera.narwal_flow_map")
        path = Path(self.hass.config.path("www", "narwal_history", f"{int(start.timestamp())}.png"))
        try:
            image = await async_get_image(self.hass, camera_id)
        except Exception as err:  # noqa: BLE001 - a missing snapshot must not lose history
            _LOGGER.warning("Narwal fork: map snapshot failed: %s", err)
            return

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(image.content)

        await self.hass.async_add_executor_job(_write)
        _LOGGER.debug("Narwal fork: map snapshot saved to %s", path)

    # --------------------------------------------------------------- lifecycle
    async def async_start(self) -> None:
        """Start listeners and install the dashboard (after platforms load)."""
        hass = self.hass
        self._unsubs.append(async_track_time_change(hass, self._async_minute, second=0))
        self._unsubs.append(hass.bus.async_listen("call_service", self._async_call_service))
        self._unsubs.append(
            async_track_state_change_event(
                hass, [self.vacuum_entity_id], self._async_vacuum_changed
            )
        )
        self._unsubs.append(
            async_track_state_change_event(
                hass,
                [self.entity_id("binary_sensor", "error", "binary_sensor.narwal_flow_error")],
                self._async_error_changed,
            )
        )
        self._unsubs.append(
            async_track_state_change_event(
                hass,
                [self.entity_id("sensor", "cleaning_area", "sensor.narwal_flow_cleaning_area")],
                self._async_area_changed,
            )
        )
        if self._migrate_enabled:
            if hass.is_running:
                self._async_migrate_enabled(None)
            else:
                self._unsubs.append(
                    hass.bus.async_listen_once(
                        EVENT_HOMEASSISTANT_STARTED, self._async_migrate_enabled
                    )
                )
        # Robot settings sensor: first read 2 min after start, then every 30 min.
        self._unsubs.append(async_call_later(hass, 120, self._async_periodic_settings))
        self._unsubs.append(
            async_track_time_interval(
                hass, self._async_periodic_settings, SETTINGS_INTERVAL
            )
        )
        from .lp_dashboard import async_setup_dashboard

        try:
            await async_setup_dashboard(self)
        except Exception:  # noqa: BLE001 - never block the integration on the dashboard
            _LOGGER.exception("Narwal fork: dashboard setup failed")

    async def _async_periodic_settings(self, _now: Any) -> None:
        """Refresh the Robot settings sensor while the robot is docked."""
        state = self.hass.states.get(self.vacuum_entity_id)
        if state is None or state.state not in ("docked", "idle"):
            return
        try:
            await self.async_read_settings("periodic", manual=False)
        except Exception:  # noqa: BLE001 - a missed refresh is harmless
            _LOGGER.debug("Narwal fork: periodic settings read failed", exc_info=True)

    @callback
    def _async_migrate_enabled(self, _event: Any) -> None:
        """Copy the old schedule automations' on/off state, once."""
        self._migrate_enabled = False
        for n in range(1, SCHEDULE_COUNT + 1):
            enabled = _usable(self.hass.states.get(f"automation.narwal_schedule_{n}"))
            if enabled is not None:
                self.data["schedules"][n - 1]["enabled"] = enabled == "on"
                _LOGGER.info(
                    "Narwal fork: schedule %d %s, copied from automation.narwal_schedule_%d;"
                    " turn that automation off so the schedule does not run twice",
                    n, enabled, n,
                )
        self.async_changed()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._pending_end is not None:
            self._pending_end()
            self._pending_end = None
        await self._store.async_save(self.data)


def _runtimes(hass: HomeAssistant) -> list[LpRuntime]:
    found = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        runtime = getattr(coordinator, "lp", None)
        if runtime is not None:
            found.append(runtime)
    return found


def _runtime_for_call(hass: HomeAssistant, call: ServiceCall) -> LpRuntime:
    from homeassistant.exceptions import HomeAssistantError

    runtimes = _runtimes(hass)
    if not runtimes:
        raise HomeAssistantError("No Narwal robot is set up")
    wanted = call.data.get("entity_id")
    if wanted:
        wanted_ids = [wanted] if isinstance(wanted, str) else list(wanted)
        for runtime in runtimes:
            if runtime.vacuum_entity_id in wanted_ids:
                return runtime
    return runtimes[0]


@callback
def async_register_lp_services(hass: HomeAssistant) -> None:
    """Register the fork's services once."""
    if hass.services.has_service(DOMAIN, SERVICE_CLEAN_ROOMS_DASHBOARD):
        return

    async def clean_rooms_dashboard(call: ServiceCall) -> None:
        runtime = _runtime_for_call(hass, call)
        await runtime.async_clean(call.data.get("rooms", "all"), call.data.get("mode"))

    async def rebuild_dashboard(call: ServiceCall) -> None:
        from .lp_dashboard import async_setup_dashboard

        runtime = _runtime_for_call(hass, call)
        await async_setup_dashboard(runtime, force=True)

    hass.services.async_register(DOMAIN, SERVICE_CLEAN_ROOMS_DASHBOARD, clean_rooms_dashboard)
    hass.services.async_register(DOMAIN, SERVICE_REBUILD_DASHBOARD, rebuild_dashboard)

    async def read_robot_settings(call: ServiceCall) -> dict[str, Any]:
        runtime = _runtime_for_call(hass, call)
        return await runtime.async_read_settings(call.data.get("label", ""))

    from homeassistant.core import SupportsResponse

    async def send_raw_command(call: ServiceCall) -> dict[str, Any]:
        from .lp_raw import async_send_raw

        runtime = _runtime_for_call(hass, call)
        return await async_send_raw(
            runtime.coordinator.client,
            call.data["topic"],
            call.data.get("payload"),
            call.data.get("payload_hex"),
            float(call.data.get("timeout", 5.0)),
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_RAW_COMMAND,
        send_raw_command,
        supports_response=SupportsResponse.ONLY,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_READ_ROBOT_SETTINGS,
        read_robot_settings,
        supports_response=SupportsResponse.OPTIONAL,
    )
