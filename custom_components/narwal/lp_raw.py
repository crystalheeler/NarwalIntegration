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

# Answers carrying the Wi-Fi password in clear text. They are only ever
# returned redacted (lp8): numbers kept, every text or bytes value replaced.
BLOCKED_TOPICS = frozenset({"developer/get_robot_info"})

# A redacted text value is shown only when it is exactly one of these label
# words (case-insensitive), so the battery block can be found by its labels.
_SAFE_LABELS = frozenset(
    {
        "battery", "bat", "battery_info", "batteryinfo", "level", "real_level",
        "reallevel", "health", "soh", "cycle", "cycles", "charge_cycles",
        "chargecycles", "current", "voltage", "temperature", "temp",
        "network", "wifi", "firmware", "device", "product",
    }
)


def redact(value: Any) -> Any:
    """Keep the shape and the numbers; hide every text and bytes value."""
    if isinstance(value, dict):
        return {key: redact(sub) for key, sub in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(sub) for sub in value]
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return f"<{len(value)} bytes>"
    if isinstance(value, str):
        if value.strip().lower() in _SAFE_LABELS:
            return f"label:{value.strip().lower()}"
        return f"<text {len(value)}>"
    return value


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
    raw = bytes.fromhex(payload_hex) if payload_hex else encode(payload or {})
    try:
        await client.wake()
    except Exception:  # noqa: BLE001 - robot may already be awake
        pass
    resp = await client.send_command(topic, raw, timeout=timeout)
    data = resp.data
    if topic in BLOCKED_TOPICS:
        data = redact(data)
    return {
        "topic": topic,
        "sent_hex": raw.hex(),
        "result": int(getattr(resp, "result_code", -1)),
        "data": _jsonable(data),
    }
