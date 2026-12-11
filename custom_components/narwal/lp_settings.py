"""Fork addition: read the robot's settings blocks on demand and diff them.

The app's settings (carpet, dock, Freo Mind, voice ...) are not broadcast by
the robot. They are only answered when asked. ``async_read_settings`` asks a
fixed list of read-only topics, saves the answers to
``/config/narwal_settings/<timestamp>.json``, logs every leaf value, and
compares them with the previous read so a before/after pair shows exactly
which value moved.

The answers are also decoded into named settings (``SETTINGS_MAP``) for the
"Robot settings" sensor, which re-reads them every 30 minutes while the robot
is docked.

``developer/get_robot_info`` is deliberately NOT read: it returns the Wi-Fi
password in clear text.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

# Read-only topics that answer locally (see docs/PROTOCOL.md section 9).
SETTINGS_TOPICS: tuple[str, ...] = (
    "config/get",
    "config/language/get_current_voice_info",
    "common/get_feature_list",
    "common/upgrade/get_firmware_version",
    "consumable/get_consumable_info",
)
# Not asked any more (lp5): on firmware v01.02.16.01 these never answer. The
# client matches answers to requests by order, so each unanswered request
# held a place for 15 s and swallowed the answer to the next command; reads
# made back to back then failed completely.
#   schedule/clean_schedule/get, clean/current_clean_task/get,
#   map/get_all_reduced_maps

_CFG = "config/get.data.2."
_VOICE = "config/language/get_current_voice_info.data.2."
_ON_OFF = {1: "on"}
_DOCK_MODES = {2: "vacuum", 3: "mop", 4: "vacuum_and_mop", 5: "vacuum_then_mop"}
_CARPET_MODES = {1: "cross", 2: "clean", 3: "vacuum_and_mop", 4: "avoid"}
_REWASH_AREA = {1: "323 ft²", 2: "215 ft²", 3: "161 ft²"}

# Decoded from the 2026-12-11 menu walk (firmware v01.02.16.01): one app
# setting changed at a time, read before and after.
# name -> (flat key, value map or None for the raw value, value when absent)
SETTINGS_MAP: dict[str, tuple[str, dict[int, str] | None, str | None]] = {
    "voice_volume": (_CFG + "1", None, None),
    "do_not_disturb": (_CFG + "4.1", _ON_OFF, "off"),
    "child_lock": (_CFG + "7", _ON_OFF, "off"),
    "no_stairs": (_CFG + "10", _ON_OFF, "off"),
    "mop_drying_intensity": (_CFG + "12", {1: "quiet", 2: "strong", 3: "smart"}, None),
    "rewash_area": (_CFG + "13", _REWASH_AREA, None),
    "new_carpet_mode": (_CFG + "15", _CARPET_MODES, None),
    "rewash_strategy": (_CFG + "18.1", {1: "by_area", 2: "smart_zone"}, None),
    "dock_button_mode": (_CFG + "21", _DOCK_MODES, None),
    "pet_friendly_mode": (_CFG + "22", _ON_OFF, "off"),
    "auto_empty": (_CFG + "27", _ON_OFF, "off"),
    "auto_empty_frequency": (_CFG + "28", {1: "smart"}, "frequent"),
    "freo_remop_limit": (_CFG + "29.1.2", None, "smart"),
    "freo_coverage": (_CFG + "29.2.2", {2: "intensive"}, "smart"),
    "freo_suction": (_CFG + "29.4.2", {3: "strong"}, "smart"),
    "freo_mop_humidity": (_CFG + "29.5.2", {3: "high"}, "smart"),
    "auto_empty_level": (_CFG + "30", {1: "quiet"}, "strong"),
    "dust_bin_bag_disinfection": (_CFG + "31", _ON_OFF, "off"),
    "hot_water_mop_wash": (_CFG + "32", _ON_OFF, "off"),
    "intensive_large_soiled_areas": (_CFG + "33", _ON_OFF, "off"),
    "obstacle_avoidance": (_CFG + "34", {1: "smart", 2: "safety"}, None),
    "voice_assistant": (_CFG + "36", _ON_OFF, "off"),
    "auto_power_off": (_CFG + "37", _ON_OFF, "off"),
    "intensive_corner_cleaning": (_CFG + "41", {1: "on", 3: "off"}, None),
    "prioritize_carpet": (_CFG + "46", {1: "off", 2: "on"}, None),
    "carpet_focus": (_CFG + "47", {1: "off", 2: "on"}, None),
    "time_zone": (_CFG + "3.1", None, None),
    "robot_language": (_VOICE + "1", None, None),
    "voice": (_VOICE + "4", None, None),
    "voice_package": (_VOICE + "2", None, None),
}
_VOICES = {"CXX_0000": "female", "CXX_0001": "male"}
_LABELS = {key: name for name, (key, _m, _a) in SETTINGS_MAP.items()}


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _seconds_to_hhmm(value: Any) -> str | None:
    secs = _as_int(value)
    if secs is None:
        return None
    return f"{secs // 3600 % 24:02d}:{secs // 60 % 60:02d}"


def decode(flat: dict[str, Any]) -> dict[str, Any]:
    """Turn a flattened read into named settings (only when config/get answered)."""
    out: dict[str, Any] = {}
    if "config/get.result" not in flat:
        return out
    voice_ok = "config/language/get_current_voice_info.result" in flat
    for name, (key, mapping, absent) in SETTINGS_MAP.items():
        if key.startswith(_VOICE) and not voice_ok:
            continue
        if key not in flat:
            if absent is not None:
                out[name] = absent
            continue
        raw = flat[key]
        if mapping is None:
            value: Any = raw
            if name == "voice":
                value = _VOICES.get(str(raw), raw)
            elif _as_int(raw) is not None and not isinstance(raw, str):
                value = _as_int(raw)
        else:
            value = mapping.get(_as_int(raw), f"unknown ({raw})")
        out[name] = value
    if out.get("do_not_disturb") == "on":
        out["do_not_disturb_start"] = _seconds_to_hhmm(flat.get(_CFG + "4.2"))
        out["do_not_disturb_end"] = _seconds_to_hhmm(flat.get(_CFG + "4.3"))
    return out


def label_change(change: str) -> str:
    """Add the decoded setting name to a diff line, when known."""
    key = change.split(":", 1)[0]
    name = _LABELS.get(key)
    return f"{name} ({change})" if name else change

# Never stored or logged.
_FORBIDDEN_TOPICS = frozenset({"developer/get_robot_info"})
_MAX_LOGGED_BYTES = 96
_KEEP_FILES = 200
SETTINGS_DIR = "narwal_settings"


def _jsonable(value: Any) -> Any:
    if isinstance(value, bytes):
        try:
            text = value.decode("utf-8")
            if text.isprintable():
                return text
        except UnicodeDecodeError:
            pass
        return "hex:" + value.hex()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts/lists into dotted paths -> leaf values."""
    out: dict[str, Any] = {}
    if isinstance(value, dict):
        for key, sub in value.items():
            out.update(flatten(sub, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(value, list):
        for idx, sub in enumerate(value):
            out.update(flatten(sub, f"{prefix}[{idx}]"))
    else:
        out[prefix] = value
    return out


def diff(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Return human-readable changes between two flattened snapshots."""
    changes: list[str] = []
    for key in sorted(set(old) | set(new)):
        before = old.get(key, "<absent>")
        after = new.get(key, "<absent>")
        if before != after:
            changes.append(f"{key}: {_short(before)} -> {_short(after)}")
    return changes


def _short(value: Any) -> str:
    text = str(value)
    if len(text) > _MAX_LOGGED_BYTES:
        return f"{text[:_MAX_LOGGED_BYTES]}...({len(text)} chars)"
    return text


class SettingsReader:
    """Reads and remembers the robot's settings snapshots."""

    def __init__(self, hass: HomeAssistant, coordinator: Any) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.last: dict[str, Any] | None = None
        self.last_time: str | None = None
        self.last_changes: list[str] = []
        self.failed: list[str] = []
        self.decoded: dict[str, Any] = {}

    async def async_read(self, label: str = "", save: bool = True) -> dict[str, Any]:
        client = self.coordinator.client
        try:
            await client.wake()
        except Exception as err:  # noqa: BLE001 — best effort, robot may be awake
            _LOGGER.debug("LP SETTINGS wake failed: %s", err)

        snapshot: dict[str, Any] = {}
        for topic in SETTINGS_TOPICS:
            if topic in _FORBIDDEN_TOPICS:
                continue
            try:
                resp = await client.send_command(topic)
                snapshot[topic] = {
                    "result": int(getattr(resp, "result_code", -1)),
                    "data": _jsonable(resp.data),
                }
            except Exception as err:  # noqa: BLE001 — record and continue
                snapshot[topic] = {"error": f"{type(err).__name__}: {err}"}

        flat = flatten(snapshot)
        if self.last is not None:
            # A topic that did not answer keeps its last answer, so a missed
            # reply is not reported as every value of it disappearing.
            for topic, block in snapshot.items():
                if "error" in block:
                    prefix = topic + "."
                    flat = {k: v for k, v in flat.items() if not k.startswith(prefix)}
                    flat.update(
                        {k: v for k, v in self.last.items() if k.startswith(prefix)}
                    )
        self.failed = [t for t, b in snapshot.items() if "error" in b]
        now = datetime.now().strftime("%Y%m%d-%H%M%S")
        changes = diff(self.last, flat) if self.last is not None else []

        _LOGGER.info(
            "LP SETTINGS READ %s label=%r topics=%d values=%d changes=%d",
            now, label, len(snapshot), len(flat), len(changes),
        )
        for key, value in flat.items():
            _LOGGER.debug("LP SETTINGS VALUE %s = %s", key, _short(value))
        changes = [label_change(c) for c in changes]
        for change in changes:
            _LOGGER.info("LP SETTINGS DIFF %s", change)

        if save or changes or self.last is None:
            await self.hass.async_add_executor_job(
                self._save, now, label, snapshot, changes
            )
        if self.failed:
            _LOGGER.info("LP SETTINGS no answer from %s", ", ".join(self.failed))
        self.last = flat
        self.last_time = now
        self.last_changes = changes
        decoded = decode(flat)
        if decoded:
            self.decoded = decoded
        return {
            "time": now,
            "label": label,
            "changes": changes,
            "values": len(flat),
            "failed": list(self.failed),
            "settings": dict(self.decoded),
        }

    def _save(
        self, now: str, label: str, snapshot: dict[str, Any], changes: list[str]
    ) -> None:
        folder = self.hass.config.path(SETTINGS_DIR)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{now}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(
                {"time": now, "label": label, "changes": changes, "snapshot": snapshot},
                fh, indent=1, default=str,
            )
        files = sorted(f for f in os.listdir(folder) if f.endswith(".json"))
        for old in files[:-_KEEP_FILES]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
