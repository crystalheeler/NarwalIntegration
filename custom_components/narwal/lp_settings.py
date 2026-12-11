"""Fork addition: read the robot's settings blocks on demand and diff them.

The app's settings (carpet, dock, Freo Mind, voice ...) are not broadcast by
the robot. They are only answered when asked. ``async_read_settings`` asks a
fixed list of read-only topics, saves the answers to
``/config/narwal_settings/<timestamp>.json``, logs every leaf value, and
compares them with the previous read so a before/after pair shows exactly
which value moved.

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
    "schedule/clean_schedule/get",
    "clean/current_clean_task/get",
    "map/get_all_reduced_maps",
)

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

    async def async_read(self, label: str = "") -> dict[str, Any]:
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
        now = datetime.now().strftime("%Y%m%d-%H%M%S")
        changes = diff(self.last, flat) if self.last is not None else []

        _LOGGER.info(
            "LP SETTINGS READ %s label=%r topics=%d values=%d changes=%d",
            now, label, len(snapshot), len(flat), len(changes),
        )
        for key, value in flat.items():
            _LOGGER.debug("LP SETTINGS VALUE %s = %s", key, _short(value))
        for change in changes:
            _LOGGER.info("LP SETTINGS DIFF %s", change)

        await self.hass.async_add_executor_job(
            self._save, now, label, snapshot, changes
        )
        self.last = flat
        self.last_time = now
        self.last_changes = changes
        return {"time": now, "label": label, "changes": changes, "values": len(flat)}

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
