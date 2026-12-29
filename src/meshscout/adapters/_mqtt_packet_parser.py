"""Pure MQTT v3.1.1 wire framing and Meshtastic JSON payload parsing helpers.

Zero disk or network I/O; operates strictly on bytes, strings, dicts, and
validated Pydantic/coordinate primitives.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Dict, Optional, Sequence, Tuple, Union

from meshscout.core.contracts import Coordinate
from meshscout.core.registry import _fuzz_coordinate


def first_not_none(sources: Sequence[Dict[str, Any]], keys: Sequence[str]) -> Any:
    """Return the first non-None value across ordered dicts and keys."""
    for src in sources:
        for key in keys:
            val = src.get(key)
            if val is not None:
                return val
    return None


def first_truthy(sources: Sequence[Dict[str, Any]], keys: Sequence[str]) -> Any:
    """Return the first truthy value across ordered dicts and keys."""
    for src in sources:
        for key in keys:
            val = src.get(key)
            if val:
                return val
    return None


def _to_float_or_none(val: Any) -> Optional[float]:
    """Convert a value to float or return None if invalid."""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _to_int_or_none(val: Any) -> Optional[int]:
    """Convert a value to int or return None if invalid."""
    if val is None:
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


def decode_mqtt_payload(
    payload_bytes_or_str: Union[bytes, str, Dict[str, Any]],
) -> Optional[Tuple[Dict[str, Any], str]]:
    """Decode raw MQTT payload bytes, JSON string, or dict into `(pkt_dict, raw_str)`."""
    if isinstance(payload_bytes_or_str, (bytes, bytearray)):
        raw_str = payload_bytes_or_str.decode("utf-8", errors="replace")
        try:
            pkt = json.loads(raw_str)
        except Exception:
            return None
    elif isinstance(payload_bytes_or_str, str):
        raw_str = payload_bytes_or_str
        try:
            pkt = json.loads(raw_str)
        except Exception:
            return None
    elif isinstance(payload_bytes_or_str, dict):
        pkt = payload_bytes_or_str
        try:
            raw_str = json.dumps(pkt)
        except Exception:
            raw_str = "{}"
    else:
        return None

    if not isinstance(pkt, dict):
        return None
    return pkt, raw_str


def extract_payload_blocks(
    pkt: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """Extract nested payload, position, user, and device_metrics dictionaries."""
    payload_obj = pkt.get("payload") if isinstance(pkt.get("payload"), dict) else {}
    pos_obj = pkt.get("position") if isinstance(pkt.get("position"), dict) else {}
    user_obj = pkt.get("user") if isinstance(pkt.get("user"), dict) else {}
    device_metrics = (
        payload_obj.get("device_metrics")
        if isinstance(payload_obj.get("device_metrics"), dict)
        else (pkt.get("device_metrics") if isinstance(pkt.get("device_metrics"), dict) else {})
    )
    return payload_obj, pos_obj, user_obj, device_metrics


def extract_normalized_coordinate(
    pkt: Dict[str, Any],
    payload_obj: Dict[str, Any],
    pos_obj: Dict[str, Any],
    apply_privacy_fuzz: bool = True,
) -> Optional[Coordinate]:
    """Extract and validate WGS84 coordinates, supporting float and 1e-7 integer formats."""
    sources = (pkt, payload_obj, pos_obj)
    lat = first_truthy(sources, ("lat", "latitude"))
    lon = first_truthy(sources, ("lon", "longitude", "lng"))

    if lat is None or lon is None:
        lat_i = first_truthy(sources, ("latitude_i",))
        lon_i = first_truthy(sources, ("longitude_i",))
        if lat_i is not None and lon_i is not None:
            lat_f_i = _to_float_or_none(lat_i)
            lon_f_i = _to_float_or_none(lon_i)
            if lat_f_i is not None and lon_f_i is not None:
                lat, lon = lat_f_i / 1e7, lon_f_i / 1e7

    lat_f = _to_float_or_none(lat)
    lon_f = _to_float_or_none(lon)
    if lat_f is None or lon_f is None:
        return None
    if (lat_f == 0.0 and lon_f == 0.0) or not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return None

    elev_raw = first_truthy(sources, ("elevation_m", "altitude", "elevation", "alt"))
    elev_f = _to_float_or_none(elev_raw)
    coord = Coordinate(lat=lat_f, lon=lon_f, elevation_m=elev_f if elev_f is not None else 0.0)
    return _fuzz_coordinate(coord) if apply_privacy_fuzz else coord


def extract_node_identity(
    topic: str,
    pkt: Dict[str, Any],
    payload_obj: Dict[str, Any],
    user_obj: Dict[str, Any],
) -> Tuple[str, str, str]:
    """Extract `(node_id, short_name, long_name)` from packet fields or MQTT topic."""
    node_id_raw = first_truthy(
        (pkt, payload_obj),
        ("from_node_id", "node_id", "sender", "from", "id", "packet_id"),
    )
    if isinstance(node_id_raw, int):
        node_id = f"!{node_id_raw:08x}"
    elif isinstance(node_id_raw, str) and node_id_raw.strip():
        node_id = node_id_raw.strip()
    else:
        topic_parts = topic.split("/") if topic else []
        node_candidate = next((p for p in reversed(topic_parts) if p.startswith("!")), "")
        node_id = node_candidate or "unknown_node"

    short_name = first_truthy(
        (pkt, payload_obj, user_obj),
        ("sender_short_name", "short_name", "shortname", "shortName"),
    )
    short_str = str(short_name) if short_name else (node_id[-4:] if len(node_id) >= 4 else node_id)

    long_name = first_truthy(
        (pkt, payload_obj, user_obj),
        ("sender_long_name", "long_name", "longname", "longName"),
    )
    long_str = str(long_name) if long_name else short_str
    return node_id, short_str, long_str


def extract_telemetry_metrics(
    pkt: Dict[str, Any],
    payload_obj: Dict[str, Any],
    user_obj: Dict[str, Any],
    device_metrics: Dict[str, Any],
) -> Dict[str, Any]:
    """Extract battery, voltage, RF signal, hop count, hardware, and channel fields."""
    battery_val = first_not_none((pkt, payload_obj, device_metrics), ("battery_pct", "battery_level"))
    volt_val = first_not_none((pkt, payload_obj, device_metrics), ("voltage",))
    snr_val = first_not_none((pkt, payload_obj), ("snr_db", "snr"))
    rssi_val = first_not_none((pkt, payload_obj), ("rssi_dbm", "rssi"))
    hops_val = first_not_none((pkt, payload_obj), ("hops_away", "hop_limit"))
    hw_val = first_not_none((pkt, payload_obj, user_obj), ("hardware_model", "hardware", "hwModel"))
    chan_val = first_not_none((pkt, payload_obj), ("channel_name", "channel"))

    return {
        "battery_pct": _to_float_or_none(battery_val),
        "voltage": _to_float_or_none(volt_val),
        "snr_db": _to_float_or_none(snr_val),
        "rssi_dbm": _to_float_or_none(rssi_val),
        "hops_away": _to_int_or_none(hops_val),
        "hardware_model": str(hw_val) if hw_val is not None else None,
        "channel": str(chan_val) if chan_val is not None else None,
        "is_synthetic": bool(pkt.get("is_synthetic", pkt.get("synthetic", False))),
    }


def normalize_mqtt_timestamp(pkt: Dict[str, Any], payload_obj: Dict[str, Any]) -> str:
    """Normalize epoch seconds/milliseconds or ISO strings into UTC ISO 8601 format."""
    ts_val = first_truthy((pkt, payload_obj), ("timestamp_iso", "last_heard_iso", "timestamp", "time"))
    if isinstance(ts_val, (int, float)):
        ts_sec = ts_val / 1000.0 if ts_val > 1e11 else float(ts_val)
        return datetime.fromtimestamp(ts_sec, tz=timezone.utc).isoformat()
    if isinstance(ts_val, str) and ts_val.strip():
        return ts_val.strip()
    return datetime.now(timezone.utc).isoformat()


def encode_mqtt_varint(value: int) -> bytes:
    """Encode an integer into MQTT v3.1.1 variable-byte Remaining Length."""
    out = bytearray()
    while True:
        encoded_byte = value % 128
        value //= 128
        if value > 0:
            encoded_byte |= 128
        out.append(encoded_byte)
        if value == 0:
            break
    return bytes(out)


def decode_mqtt_varint(buf: Union[bytes, bytearray], offset: int = 1) -> Tuple[Optional[int], int]:
    """Decode MQTT v3.1.1 variable-byte Remaining Length from `buf` at `offset`."""
    multiplier = 1
    value = 0
    idx = offset
    while idx < len(buf):
        encoded_byte = buf[idx]
        idx += 1
        value += (encoded_byte & 127) * multiplier
        if (encoded_byte & 128) == 0:
            return value, idx - offset
        multiplier *= 128
        if multiplier > 128 * 128 * 128:
            raise ValueError("Malformed MQTT variable-length integer")
    return None, 0


def build_mqtt_connect_packet(
    client_id: str,
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> bytes:
    """Build a standard MQTT v3.1.1 CONNECT packet with optional credentials."""
    proto_name = b"MQTT"
    flags = 0x02 | (0x80 if username is not None else 0) | (0x40 if password is not None else 0)
    var_header = len(proto_name).to_bytes(2, "big") + proto_name + bytes([4, flags]) + (30).to_bytes(2, "big")
    client_bytes = client_id.encode("utf-8")
    payload = bytearray(len(client_bytes).to_bytes(2, "big") + client_bytes)
    for cred in (username, password):
        if cred is not None:
            cred_bytes = cred.encode("utf-8")
            payload += len(cred_bytes).to_bytes(2, "big") + cred_bytes
    remaining_len = len(var_header) + len(payload)
    return bytes([0x10]) + encode_mqtt_varint(remaining_len) + var_header + bytes(payload)


def build_mqtt_subscribe_packet(packet_id: int, topic: str) -> bytes:
    """Build a standard MQTT v3.1.1 SUBSCRIBE packet for a single topic (QoS 0)."""
    var_header = packet_id.to_bytes(2, "big")
    topic_bytes = topic.encode("utf-8")
    payload = len(topic_bytes).to_bytes(2, "big") + topic_bytes + bytes([0x00])
    return bytes([0x82]) + encode_mqtt_varint(len(var_header) + len(payload)) + var_header + payload


def decode_publish_frame(packet_bytes: bytes, varint_bytes: int, qos: int) -> Tuple[str, bytes]:
    """Extract `(topic_str, payload_bytes)` from a complete MQTT v3.1.1 PUBLISH frame."""
    payload_offset = 1 + varint_bytes
    top_len = int.from_bytes(packet_bytes[payload_offset : payload_offset + 2], "big")
    topic_start = payload_offset + 2
    topic_str = packet_bytes[topic_start : topic_start + top_len].decode("utf-8", errors="replace")
    data_start = topic_start + top_len + (2 if qos > 0 else 0)
    return topic_str, packet_bytes[data_start:]
