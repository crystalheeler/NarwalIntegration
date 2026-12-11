"""Fork addition: install the Vacuum dashboard and its map card.

On the first start of a robot:

* If the dashboard ``narwal-vacuum`` does not exist, it is created from
  ``lp_dashboard_template.json`` (the crystalheeler dashboard: Clean, Schedule,
  History and Settings pages). Room outlines and names come from the robot map.
* If it already exists (made by hand with the old helpers), only the entity ids
  of the old helpers, automations and script are switched to this
  integration's entities. Nothing else in it changes.
* The Xiaomi Vacuum Map Card (MIT, v2.4.1 with the one-bar control patch) is
  served from this integration and added as a dashboard resource, unless a
  copy of that card is already installed.

``narwal.rebuild_dashboard`` rebuilds the dashboard from the template (it
overwrites manual edits to that dashboard).
"""

from __future__ import annotations

import copy
import json
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

if TYPE_CHECKING:
    from .lp_runtime import LpRuntime

_LOGGER = logging.getLogger(__name__)

DASHBOARD_URL = "narwal-vacuum"
DASHBOARD_TITLE = "Vacuum"
DASHBOARD_ICON = "mdi:robot-vacuum"
TEMPLATE_PREFIX = "narwal_flow"
CARD_FILE = Path(__file__).parent / "www" / "xiaomi-vacuum-map-card.js"
CARD_URL = "/narwal_lp/xiaomi-vacuum-map-card.js"
CARD_VERSION = "2.4.1-lp1"
_STATIC_KEY = "narwal_lp_static_registered"
_NAMES_RE = re.compile(r"\{% set names = \{[^}]*\} %\}")


def old_id_replacements(runtime: LpRuntime) -> list[tuple[re.Pattern[str], str]]:
    """Map the old hand-made helper ids to this integration's entity ids."""
    pairs: list[tuple[str, str]] = []
    for n in (1, 2):
        pairs += [
            (
                f"automation.narwal_schedule_{n}",
                runtime.entity_id("switch", f"lp_schedule_{n}", f"switch.narwal_flow_schedule_{n}"),
            ),
            (
                f"input_datetime.narwal_schedule_{n}_time",
                runtime.entity_id(
                    "time", f"lp_schedule_{n}_time", f"time.narwal_flow_schedule_{n}_time"
                ),
            ),
            (
                f"input_select.narwal_schedule_{n}_days",
                runtime.entity_id(
                    "select", f"lp_schedule_{n}_days", f"select.narwal_flow_schedule_{n}_days"
                ),
            ),
            (
                f"input_select.narwal_schedule_{n}_mode",
                runtime.entity_id(
                    "select", f"lp_schedule_{n}_mode", f"select.narwal_flow_schedule_{n}_mode"
                ),
            ),
            (
                f"input_text.narwal_schedule_{n}_rooms",
                runtime.entity_id(
                    "text", f"lp_schedule_{n}_rooms", f"text.narwal_flow_schedule_{n}_rooms"
                ),
            ),
        ]
    for n in range(1, 9):
        pairs.append(
            (
                f"input_text.narwal_history_{n}",
                runtime.entity_id("sensor", f"lp_history_{n}", f"sensor.narwal_flow_history_{n}"),
            )
        )
    pairs.append(("script.narwal_clean_rooms", "narwal.clean_rooms_dashboard"))
    return [
        (re.compile(re.escape(old) + r"(?![a-z0-9_])"), new) for old, new in pairs
    ]


def convert_old_ids(config: dict[str, Any], runtime: LpRuntime) -> tuple[dict[str, Any], int]:
    """Return config with old helper ids replaced, and how many were replaced."""
    text = json.dumps(config)
    total = 0
    for pattern, new in old_id_replacements(runtime):
        text, count = pattern.subn(new, text)
        total += count
    return json.loads(text), total


def _robot_prefix(runtime: LpRuntime) -> str:
    object_id = runtime.vacuum_entity_id.split(".", 1)[1]
    return object_id.removesuffix("_vacuum") or TEMPLATE_PREFIX


def _room_selections(rooms: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    selections = []
    for room_id, room in sorted(rooms.items()):
        if not room.get("outline"):
            continue
        x, y = int(round(room["pos_x"])), int(round(room["pos_y"]))
        selections.append(
            {
                "id": str(room_id),
                "outline": room["outline"],
                "icon": {"name": "mdi:broom", "x": x, "y": y},
                "label": {"text": room["name"], "x": x, "y": y, "offset_y": 22},
            }
        )
    return selections


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


async def _async_robot_rooms(runtime: LpRuntime) -> dict[int, dict[str, Any]]:
    from .lp_rooms import build_rooms

    state = getattr(runtime.coordinator.client, "state", None)
    static_map = getattr(state, "map_data", None)
    if static_map is None:
        return {}
    try:
        return await runtime.hass.async_add_executor_job(build_rooms, static_map)
    except Exception:  # noqa: BLE001 - fall back to the template rooms
        _LOGGER.exception("Narwal fork: could not read rooms from the robot map")
        return {}


async def async_build_config(runtime: LpRuntime) -> dict[str, Any]:
    """Build the dashboard config for this robot from the template."""
    hass = runtime.hass
    raw = await hass.async_add_executor_job(
        (Path(__file__).parent / "lp_dashboard_template.json").read_text, "utf-8"
    )
    prefix = _robot_prefix(runtime)
    if prefix != TEMPLATE_PREFIX:
        raw = raw.replace(f".{TEMPLATE_PREFIX}_", f".{prefix}_")
    config = json.loads(raw)

    rooms = await _async_robot_rooms(runtime)
    if rooms:
        names = {room_id: room["name"] for room_id, room in sorted(rooms.items())}
        literal = "{% set names = {" + ",".join(
            f"{room_id}:{name!r}" for room_id, name in names.items()
        ) + "} %}"
        selections = _room_selections(rooms)
        for node in _walk(config):
            if node.get("selection_type") == "ROOM" and selections:
                node["predefined_selections"] = selections
                node["max_selections"] = len(selections)
            content = node.get("content")
            if isinstance(content, str) and "{% set names" in content:
                node["content"] = _NAMES_RE.sub(lambda _m: literal, content)
    else:
        _LOGGER.warning(
            "Narwal fork: robot map not loaded yet, the dashboard uses the template rooms;"
            " run narwal.rebuild_dashboard once the map shows"
        )
    return config


def _dashboards_collection(hass: HomeAssistant) -> Any:
    handlers = hass.data.get("websocket_api", {})
    handler = handlers.get("lovelace/dashboards/list")
    if not handler:
        return None
    return getattr(handler[0], "__self__", None) and handler[0].__self__.storage_collection


async def _async_card_resource(hass: HomeAssistant) -> None:
    """Serve the bundled map card and add it as a resource when missing."""
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    if not CARD_FILE.exists():
        return
    if not hass.data.get(_STATIC_KEY):
        from homeassistant.components.http import StaticPathConfig

        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_URL, str(CARD_FILE), True)]
        )
        hass.data[_STATIC_KEY] = True

    resources = hass.data[LOVELACE_DATA].resources
    if not hasattr(resources, "async_create_item"):
        _LOGGER.info("Narwal fork: dashboard resources are in YAML mode, add %s yourself", CARD_URL)
        return
    await resources.async_get_info()
    for item in resources.async_items():
        if "xiaomi-vacuum-map-card" in str(item.get("url", "")):
            return
    await resources.async_create_item(
        {"res_type": "module", "url": f"{CARD_URL}?v={CARD_VERSION}"}
    )
    _LOGGER.info("Narwal fork: added the map card resource %s", CARD_URL)


async def async_setup_dashboard(runtime: LpRuntime, force: bool = False) -> None:
    """Create, migrate or rebuild the Vacuum dashboard."""
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    hass = runtime.hass
    if LOVELACE_DATA not in hass.data:
        _LOGGER.warning("Narwal fork: dashboards are not loaded, Vacuum dashboard skipped")
        return
    await _async_card_resource(hass)

    dashboards = hass.data[LOVELACE_DATA].dashboards
    existing = dashboards.get(DASHBOARD_URL)

    if existing is not None and not force:
        try:
            config = await existing.async_load(False)
        except Exception:  # noqa: BLE001 - empty dashboard
            config = None
        if config:
            new_config, count = convert_old_ids(copy.deepcopy(config), runtime)
            if count:
                await existing.async_save(new_config)
                _LOGGER.info(
                    "Narwal fork: switched %d old helper references on the Vacuum dashboard",
                    count,
                )
            runtime.data["dashboard_installed"] = True
            runtime.async_changed()
            return

    if runtime.data.get("dashboard_installed") and existing is None and not force:
        # The user deleted the dashboard after we installed it: respect that.
        return

    config = await async_build_config(runtime)
    if existing is None:
        collection = _dashboards_collection(hass)
        if collection is None:
            _LOGGER.warning("Narwal fork: cannot create dashboards on this HA version")
            return
        await collection.async_create_item(
            {
                "url_path": DASHBOARD_URL,
                "title": DASHBOARD_TITLE,
                "icon": DASHBOARD_ICON,
                "show_in_sidebar": True,
                "require_admin": False,
                "mode": "storage",
            }
        )
        existing = dashboards.get(DASHBOARD_URL)
        if existing is None:
            _LOGGER.warning("Narwal fork: the Vacuum dashboard was not created")
            return
    await existing.async_save(config)
    runtime.data["dashboard_installed"] = True
    runtime.async_changed()
    _LOGGER.info("Narwal fork: Vacuum dashboard %s", "rebuilt" if force else "created")
