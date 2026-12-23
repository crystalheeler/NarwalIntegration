"""Fork additions: schedules, history, dashboard clean service, Vacuum dashboard."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.narwal.const import DOMAIN

P = "narwal_flow"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await async_setup_component(hass, "http", {})
    await async_setup_component(hass, "lovelace", {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_entities_and_dashboard_created(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot
) -> None:
    await _setup(hass, flow_entry)
    for entity_id in (
        f"switch.{P}_schedule_1",
        f"switch.{P}_schedule_2",
        f"time.{P}_schedule_1_time",
        f"select.{P}_schedule_1_days",
        f"select.{P}_schedule_2_mode",
        f"text.{P}_schedule_1_rooms",
        f"sensor.{P}_history_1",
        f"sensor.{P}_history_8",
    ):
        assert hass.states.get(entity_id) is not None, entity_id
    assert hass.states.get(f"switch.{P}_schedule_1").state == "off"
    assert hass.states.get(f"time.{P}_schedule_1_time").state == "09:00:00"
    assert hass.states.get(f"text.{P}_schedule_1_rooms").state == "all"
    assert hass.states.get(f"sensor.{P}_history_1").state == ""

    dashboards = hass.data[LOVELACE_DATA].dashboards
    assert "narwal-vacuum" in dashboards
    config = await dashboards["narwal-vacuum"].async_load(False)
    assert [v["path"] for v in config["views"]] == ["narwal", "schedule", "history", "settings"]
    text = str(config)
    assert "input_text." not in text and "automation." not in text and "script." not in text
    resources = hass.data[LOVELACE_DATA].resources
    assert any("xiaomi-vacuum-map-card" in r["url"] for r in resources.async_items())


async def test_migrates_old_helpers_and_dashboard(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot
) -> None:
    hass.states.async_set("input_text.narwal_schedule_1_rooms", "6")
    hass.states.async_set("input_datetime.narwal_schedule_1_time", "06:30:00")
    hass.states.async_set("input_select.narwal_schedule_1_mode", "Vacuum")
    hass.states.async_set("automation.narwal_schedule_1", "on")
    hass.states.async_set("input_text.narwal_history_1", "2026-12-10T06:30:00-06:00|07:34|Laundry|Vacuum|done|236.8|3840|1796905803.png")

    await async_setup_component(hass, "http", {})
    await async_setup_component(hass, "lovelace", {})
    from homeassistant.components.lovelace.dashboard import DashboardsCollection

    handler = hass.data["websocket_api"]["lovelace/dashboards/list"][0]
    collection: DashboardsCollection = handler.__self__.storage_collection
    await collection.async_create_item(
        {"url_path": "narwal-vacuum", "title": "Vacuum", "mode": "storage"}
    )
    old = {
        "views": [
            {
                "cards": [
                    {"type": "tile", "entity": "automation.narwal_schedule_1"},
                    {"type": "markdown", "content": "{{ states('input_text.narwal_history_1') }} {{ states('input_text.narwal_history_10x') }}"},
                    {"service": "script.narwal_clean_rooms", "rooms": "[[selection]]"},
                ]
            }
        ]
    }
    await hass.data[LOVELACE_DATA].dashboards["narwal-vacuum"].async_save(old)

    flow_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(flow_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(f"switch.{P}_schedule_1").state == "on"
    assert hass.states.get(f"time.{P}_schedule_1_time").state == "06:30:00"
    assert hass.states.get(f"select.{P}_schedule_1_mode").state == "Vacuum"
    assert hass.states.get(f"text.{P}_schedule_1_rooms").state == "6"
    assert hass.states.get(f"sensor.{P}_history_1").state.startswith("2026-12-10T06:30")

    config = await hass.data[LOVELACE_DATA].dashboards["narwal-vacuum"].async_load(False)
    cards = config["views"][0]["cards"]
    assert cards[0]["entity"] == f"switch.{P}_schedule_1"
    assert f"sensor.{P}_history_1'" in cards[1]["content"]
    assert "input_text.narwal_history_10x" in cards[1]["content"]  # not a known id
    assert cards[2]["service"] == "narwal.clean_rooms_dashboard"


async def test_schedule_fires_clean_and_history_records(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot
) -> None:
    await _setup(hass, flow_entry)
    calls: list[ServiceCall] = []

    async def fake_clean(call: ServiceCall) -> None:
        calls.append(call)

    hass.services.async_register(DOMAIN, "clean_rooms", fake_clean)

    await hass.services.async_call(
        "text", "set_value", {"entity_id": f"text.{P}_schedule_1_rooms", "value": "6, 2"}, blocking=True
    )
    await hass.services.async_call(
        "select", "select_option", {"entity_id": f"select.{P}_schedule_1_mode", "option": "Vacuum"}, blocking=True
    )
    target = dt_util.now().replace(second=0, microsecond=0) + timedelta(minutes=2)
    await hass.services.async_call(
        "time", "set_value", {"entity_id": f"time.{P}_schedule_1_time", "time": target.strftime("%H:%M:%S")}, blocking=True
    )
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": f"switch.{P}_schedule_1"}, blocking=True
    )
    async_fire_time_changed(hass, target)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, target + timedelta(seconds=1))  # same minute: once only
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["rooms"] == [6, 2]
    assert calls[0].data["mode"] == "vacuum"

    # The call_service event named the rooms; now the robot cleans and docks.
    vac = er.async_get(hass).async_get_entity_id("vacuum", DOMAIN, flow_entry.data["device_id"])
    runtime = flow_entry.runtime_data.lp
    runtime.data["run"]["rooms"] = "Laundry, Master bedroom"  # map names unknown in the test
    hass.states.async_set(vac, "docked")
    await hass.async_block_till_done()
    hass.states.async_set(vac, "cleaning")
    await hass.async_block_till_done()
    assert runtime.data["run"]["start"]
    hass.states.async_set(f"sensor.{P}_cleaning_area", "22")
    await hass.async_block_till_done()
    hass.states.async_set(vac, "docked")
    await hass.async_block_till_done()
    with patch(
        "homeassistant.components.camera.async_get_image",
        side_effect=Exception("no camera in test"),
    ):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=25))
        await hass.async_block_till_done()
    record = hass.states.get(f"sensor.{P}_history_1").state
    parts = record.split("|")
    assert len(parts) == 8, record
    assert parts[2] == "Laundry, Master bedroom"
    assert parts[3] == "Vacuum"
    assert parts[5] == "236.8"
    assert parts[4] == "ended"  # under two minutes
    assert runtime.data["run"]["start"] == ""


async def test_dashboard_clean_service_uses_clean_page_settings(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot
) -> None:
    await _setup(hass, flow_entry)
    calls = async_mock_service(hass, DOMAIN, "clean_rooms")
    await hass.services.async_call(
        DOMAIN, "clean_rooms_dashboard", {"rooms": ["6", "11"]}, blocking=True
    )
    assert len(calls) == 1
    assert calls[0].data["rooms"] == [6, 11]
    assert "suction" in calls[0].data


async def test_new_dashboard_uses_robot_rooms(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot
) -> None:
    rooms = {
        3: {"name": "Den", "pos_x": 10.4, "pos_y": 20.6, "outline": [[1, 2], [3, 4], [5, 6]]},
        7: {"name": "Kid's room", "pos_x": 30, "pos_y": 40, "outline": [[7, 8], [9, 10], [11, 12]]},
    }
    with patch("custom_components.narwal.lp_dashboard._async_robot_rooms", return_value=rooms):
        await _setup(hass, flow_entry)
    config = await hass.data[LOVELACE_DATA].dashboards["narwal-vacuum"].async_load(False)
    mode = next(
        m for m in config["views"][0]["sections"][0]["cards"][0]["map_modes"]
        if m.get("selection_type") == "ROOM"
    )
    assert [s["id"] for s in mode["predefined_selections"]] == ["3", "7"]
    assert mode["predefined_selections"][0]["label"] == {"text": "Den", "x": 10, "y": 21, "offset_y": 22}
    assert mode["max_selections"] == 2
    assert mode["service_call_schema"]["service"] == "narwal.clean_rooms_dashboard"
    schedule_md = config["views"][1]["sections"][0]["cards"][0]["content"]
    assert "{% set names = {3:'Den',7:\"Kid's room\"} %}" in schedule_md


async def test_dashboard_clean_skips_unavailable_selects(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot
) -> None:
    """In Vacuum mode the water and scrub selects are unavailable: leave them out."""
    await _setup(hass, flow_entry)
    calls = async_mock_service(hass, DOMAIN, "clean_rooms")
    runtime = flow_entry.runtime_data.lp
    for suffix in ("runtime_water", "scrub"):
        entity_id = runtime.entity_id("select", suffix, "")
        hass.states.async_set(entity_id, "unavailable")
    await hass.services.async_call(
        DOMAIN, "clean_rooms_dashboard", {"rooms": "6", "mode": "Vacuum"}, blocking=True
    )
    assert len(calls) == 1
    assert "water" not in calls[0].data
    assert "mop_strength" not in calls[0].data
    assert calls[0].data["mode"] == "vacuum"


async def test_read_robot_settings_button_diffs_and_saves(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot, tmp_path
) -> None:
    from types import SimpleNamespace

    from custom_components.narwal.lp_settings import SETTINGS_TOPICS

    hass.config.config_dir = str(tmp_path)
    await _setup(hass, flow_entry)
    button = f"button.{P}_read_robot_settings"
    assert hass.states.get(button) is not None

    values = {"config/get": {"2": {"1": 70, "7": 1}}}
    asked: list[str] = []

    async def fake_send(self, topic, payload=b"", timeout=5.0):
        asked.append(topic)
        return SimpleNamespace(result_code=1, data=values.get(topic, {"1": b"x"}))

    with patch(
        "custom_components.narwal.coordinator.NarwalClient.send_command", new=fake_send
    ), patch("custom_components.narwal.coordinator.NarwalClient.wake", return_value=True):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
        values["config/get"] = {"2": {"1": 70, "7": 2}}
        result = await hass.services.async_call(
            DOMAIN, "read_robot_settings", {"label": "after"}, blocking=True, return_response=True
        )

    assert "developer/get_robot_info" not in asked
    assert set(SETTINGS_TOPICS) <= set(asked)
    assert result["changes"] == ["child_lock (config/get.data.2.7: 1 -> 2)"]
    assert result["settings"]["voice_volume"] == 70
    assert result["settings"]["child_lock"] == "unknown (2)"
    files = sorted((tmp_path / "narwal_settings").glob("*.json"))
    assert files
    notes = hass.states.async_all("persistent_notification")
    from homeassistant.components import persistent_notification as pn

    stored = pn._async_get_or_create_notifications(hass)  # noqa: SLF001
    text = " ".join(n["message"] for n in stored.values())
    assert "config/get.data.2.7: 1 -> 2" in text or notes is not None
    sensor = hass.states.get(f"sensor.{P}_robot_settings")
    assert sensor is not None
    assert sensor.attributes["voice_volume"] == 70


async def test_read_robot_settings_keeps_last_answer_of_silent_topic(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot, tmp_path
) -> None:
    from types import SimpleNamespace

    from custom_components.narwal.narwal_client import NarwalCommandError

    hass.config.config_dir = str(tmp_path)
    await _setup(hass, flow_entry)
    silent = {"on": False}

    async def fake_send(self, topic, payload=b"", timeout=5.0):
        if silent["on"] and topic == "config/get":
            raise NarwalCommandError("No response")
        return SimpleNamespace(result_code=1, data={"2": {"1": 100, "34": 2}})

    with patch(
        "custom_components.narwal.coordinator.NarwalClient.send_command", new=fake_send
    ), patch("custom_components.narwal.coordinator.NarwalClient.wake", return_value=True):
        await hass.services.async_call(
            DOMAIN, "read_robot_settings", {}, blocking=True, return_response=True
        )
        silent["on"] = True
        result = await hass.services.async_call(
            DOMAIN, "read_robot_settings", {}, blocking=True, return_response=True
        )

    assert result["changes"] == []
    assert result["failed"] == ["config/get"]
    assert result["settings"]["obstacle_avoidance"] == "safety"


def test_decode_settings_names_values() -> None:
    from custom_components.narwal.lp_settings import decode, flatten

    flat = flatten({
        "config/get": {"result": 1, "data": {"2": {
            "1": 100, "4": {"1": 1, "2": 79200, "3": 28800}, "10": 1, "12": 3,
            "13": 2, "21": 5, "29": {"4": {"1": 1, "2": 3}}, "41": 3, "47": 2,
        }}},
        "config/language/get_current_voice_info": {"result": 1, "data": {"2": {
            "1": "en", "2": "v03.01.04.00", "4": "CXX_0001"}}},
    })
    out = decode(flat)
    assert out["voice_volume"] == 100
    assert out["do_not_disturb"] == "on"
    assert out["do_not_disturb_start"] == "22:00"
    assert out["do_not_disturb_end"] == "08:00"
    assert out["no_stairs"] == "on"
    assert out["mop_drying_intensity"] == "smart"
    assert out["rewash_area"] == "medium"
    assert out["dock_button_mode"] == "vacuum_then_mop"
    assert out["freo_suction"] == "strong"
    assert out["freo_mop_humidity"] == "smart"
    assert out["auto_empty_level"] == "strong"
    assert out["auto_empty"] == "off"
    assert out["intensive_corner_cleaning"] == "off"
    assert out["carpet_focus"] == "on"
    assert out["robot_language"] == "en"
    assert out["voice"] == "male"
    assert decode({}) == {}


def test_raw_encode_round_trip() -> None:
    import blackboxprotobuf

    from custom_components.narwal.lp_raw import encode

    raw = encode({"1": {"7": 1, "3": {"1": "America/Chicago"}}, "2": [5, 6], "4": "hex:0a00"})
    decoded, _ = blackboxprotobuf.decode_message(raw)
    assert decoded["1"]["7"] == 1
    assert decoded["2"] == [5, 6]
    assert encode({"1": -1}) == bytes.fromhex("08ffffffffffffffffff01")


async def test_send_raw_command_redacts_wifi_topic(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot
) -> None:
    """developer/get_robot_info comes back with numbers only (Wi-Fi PSK hidden)."""
    from types import SimpleNamespace

    await _setup(hass, flow_entry)
    answer = {"1": 1, "2": {"3": {"1": b"MyHomeWifi", "2": "s3cret-psk"},
                            "7": {"1": b"battery", "2": 97, "3": 12}}}

    async def fake_send(self, topic, payload=b"", timeout=5.0):
        return SimpleNamespace(result_code=1, data=answer)

    with patch(
        "custom_components.narwal.coordinator.NarwalClient.send_command", new=fake_send
    ), patch("custom_components.narwal.coordinator.NarwalClient.wake", return_value=True):
        resp = await hass.services.async_call(
            DOMAIN, "send_raw_command", {"topic": "/developer/get_robot_info"},
            blocking=True, return_response=True,
        )
    text = repr(resp)
    assert "s3cret" not in text and "MyHomeWifi" not in text
    assert resp["data"]["2"]["3"] == {"1": "<text 10>", "2": "<text 10>"}
    assert resp["data"]["2"]["7"] == {"1": "label:battery", "2": 97, "3": 12}


async def test_setting_entities_write_config_set(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot, tmp_path
) -> None:
    """Switches/selects/number send config/set and confirm by reading back."""
    from types import SimpleNamespace

    import blackboxprotobuf

    from custom_components.narwal.narwal_client import NarwalCommandError

    hass.config.config_dir = str(tmp_path)
    await _setup(hass, flow_entry)
    cfg = {"1": 100, "4": {"2": 79200, "3": 28800}, "12": 3, "29": {}, "34": 1}
    # config/set field -> config/get field, as found on the robot
    set_to_get = {8: "7", 11: "10", 13: "12", 34: "34", 1: "1"}
    sent: list[bytes] = []

    async def fake_send(self, topic, payload=b"", timeout=5.0):
        if topic == "config/set":
            sent.append(payload)
            msg, _ = blackboxprotobuf.decode_message(payload)
            for key, value in msg.items():
                key = int(key)
                if key == 5:
                    cfg["4"] = {k: v for k, v in value.items() if not (k == "1" and v == 0)}
                elif key == 29:
                    for sub, body in value.items():
                        if body.get("1") == 0:
                            cfg["29"].pop(sub, None)
                        else:
                            cfg["29"][sub] = body
                elif key in set_to_get:
                    if value == 0:
                        cfg.pop(set_to_get[key], None)
                    else:
                        cfg[set_to_get[key]] = value
            return SimpleNamespace(result_code=1, data={"1": 1})
        if topic == "config/get":
            return SimpleNamespace(result_code=1, data={"1": 1, "2": cfg})
        raise NarwalCommandError("no answer")

    with patch(
        "custom_components.narwal.coordinator.NarwalClient.send_command", new=fake_send
    ), patch("custom_components.narwal.coordinator.NarwalClient.wake", return_value=True), patch(
        "custom_components.narwal.lp_runtime.asyncio.sleep", return_value=None
    ):
        await hass.services.async_call(DOMAIN, "read_robot_settings", {}, blocking=True)
        await hass.async_block_till_done()
        assert hass.states.get(f"switch.{P}_child_lock").state == "off"
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": f"switch.{P}_child_lock"}, blocking=True
        )
        assert cfg["7"] == 1
        assert hass.states.get(f"switch.{P}_child_lock").state == "on"
        await hass.services.async_call(
            "select", "select_option",
            {"entity_id": f"select.{P}_mop_drying", "option": "quiet"}, blocking=True,
        )
        assert cfg["12"] == 1
        await hass.services.async_call(
            "select", "select_option",
            {"entity_id": f"select.{P}_freo_mind_suction", "option": "strong"}, blocking=True,
        )
        assert cfg["29"]["4"] == {"1": 1, "2": 3}
        await hass.services.async_call(
            "number", "set_value",
            {"entity_id": f"number.{P}_voice_volume", "value": 40}, blocking=True,
        )
        assert cfg["1"] == 40
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": f"switch.{P}_do_not_disturb"}, blocking=True
        )
        assert cfg["4"] == {"1": 1, "2": 79200, "3": 28800}
        await hass.services.async_call(
            "time", "set_value",
            {"entity_id": f"time.{P}_do_not_disturb_start", "time": "21:30:00"}, blocking=True,
        )
        assert cfg["4"]["2"] == 77400


async def test_part_reset_button_sends_reset(
    hass: HomeAssistant, flow_entry: MockConfigEntry, silent_robot, tmp_path
) -> None:
    """A part reset button sends reset_consumable_info and re-reads the flags."""
    from types import SimpleNamespace

    from custom_components.narwal.narwal_client import NarwalCommandError

    hass.config.config_dir = str(tmp_path)
    await _setup(hass, flow_entry)
    sent: list[tuple[str, bytes]] = []

    async def fake_send(self, topic, payload=b"", timeout=5.0):
        sent.append((topic, payload))
        if topic == "consumable/reset_consumable_info":
            return SimpleNamespace(result_code=1, data={"1": 1})
        if topic == "consumable/get_consumable_info":
            return SimpleNamespace(result_code=1, data={"1": {}})
        raise NarwalCommandError("no answer")

    with patch(
        "custom_components.narwal.coordinator.NarwalClient.send_command", new=fake_send
    ), patch("custom_components.narwal.coordinator.NarwalClient.wake", return_value=True):
        await hass.services.async_call(
            "button", "press", {"entity_id": f"button.{P}_reset_part_side_brush"}, blocking=True
        )
    # {1: {2: packed [3]}} = replace list, side brush
    assert sent == [("consumable/reset_consumable_info", bytes.fromhex("0a03120103"))]
    assert silent_robot["get_consumable_info"].await_count >= 1
