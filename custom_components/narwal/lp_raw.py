"""Fork addition: send one raw command to the robot (debug / protocol work).

``narwal.send_raw_command`` takes a topic and a payload given as nested
``{field_number: value}`` (ints become varints, strings UTF-8, ``hex:..``
strings raw bytes, dicts nested messages, lists repeated fields) or as
``payload_hex``. It returns the decoded answer. Used to work out how the
robot accepts writes (config/set, map/operation, ...).
"""

from __future__ import annotations

from typing import Any

from .lp_settings import _jsonable

BLOCKED_TOPICS = frozenset({"developer/get_robot_info"})  # Wi-Fi password in clear text


def _varint(value: int) -> bytes:
    if value < 0:
        value += 1 << 64
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _field(number: int, value: Any) -> bytes:
    if isinstance(value, bool):
        value = int(value)
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    if isinstance(value, dict):
        body = encode(value)
    elif isinstance(value, (bytes, bytearray)):
        body = bytes(value)
    elif isinstance(value, str) and value.startswith("hex:"):
        body = bytes.fromhex(value[4:])
    elif isinstance(value, str):
        body = value.encode("utf-8")
    else:
        raise ValueError(f"field {number}: unsupported value {value!r}")
    return _varint((number << 3) | 2) + _varint(len(body)) + body


def encode(message: dict[Any, Any]) -> bytes:
    """Encode ``{field: value}`` as protobuf (fields in numeric order)."""
    out = bytearray()
    for key in sorted(message, key=lambda k: int(k)):
        value = message[key]
        values = value if isinstance(value, list) else [value]
        for item in values:
            out += _field(int(key), item)
    return bytes(out)


async def async_send_raw(
    client: Any, topic: str, payload: dict[Any, Any] | None, payload_hex: str | None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    topic = topic.strip().strip("/")
    if topic in BLOCKED_TOPICS:
        raise ValueError(f"{topic} is blocked (it returns the Wi-Fi password)")
    raw = bytes.fromhex(payload_hex) if payload_hex else encode(payload or {})
    try:
        await client.wake()
    except Exception:  # noqa: BLE001 - robot may already be awake
        pass
    resp = await client.send_command(topic, raw, timeout=timeout)
    return {
        "topic": topic,
        "sent_hex": raw.hex(),
        "result": int(getattr(resp, "result_code", -1)),
        "data": _jsonable(resp.data),
    }
