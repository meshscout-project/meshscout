"""Live Meshtastic MQTT telemetry adapter and regional stream ingest worker.

Subscribes to regional Meshtastic MQTT JSON topic trees (e.g. msh/US/VT/2/json/#,
msh/CA/QC/2/json/#), parses geodetic positions and telemetry metrics, and persists
them into the unified regional offline cache.
Zero runtime dependencies beyond pydantic>=2.0.0 and standard library.
"""

from __future__ import annotations

import logging
from pathlib import Path
import socket
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from pydantic import BaseModel, ConfigDict

from meshscout.adapters._mqtt_packet_parser import (
    build_mqtt_connect_packet as _build_mqtt_connect_packet,
    build_mqtt_subscribe_packet as _build_mqtt_subscribe_packet,
    decode_mqtt_payload,
    decode_mqtt_varint as _decode_mqtt_varint,
    decode_publish_frame,
    encode_mqtt_varint as _encode_mqtt_varint,
    extract_node_identity,
    extract_normalized_coordinate,
    extract_payload_blocks,
    extract_telemetry_metrics,
    normalize_mqtt_timestamp,
)
from meshscout.adapters.telemetry_cache import TelemetryNode, UnifiedTelemetryCache

logger = logging.getLogger(__name__)

_CA_PROVINCES = frozenset({"QC", "ON", "NB", "NS", "BC", "AB", "MB", "SK", "NL", "PE", "YT", "NT", "NU"})


class BrokerSyncOptions(BaseModel):
    """Frozen configuration options for syncing telemetry from an MQTT broker."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    broker_host: str = "mqtt.meshtastic.org"
    broker_port: int = 1883
    state_code: str = "VT"
    topics: Optional[Tuple[str, ...]] = None
    db_path: Optional[Union[str, Path]] = None
    timeout_seconds: float = 3.0
    max_packets: int = 100
    apply_privacy_fuzz: bool = True
    username: Optional[str] = None
    password: Optional[str] = None
    use_tls: bool = False


def get_regional_mqtt_topics(state_code: str) -> List[str]:
    """Return default public Meshtastic MQTT topic patterns for a given state or region code."""
    raw_code = (state_code or "").strip().upper() or "VT"
    for sep in ("/", "_", "-"):
        if sep in raw_code:
            country, region = raw_code.split(sep, 1)
            break
    else:
        country, region = ("CA", raw_code) if raw_code in _CA_PROVINCES else ("US", raw_code)

    return [
        f"msh/{country}/{region}/2/json/#",
        f"msh/{country}/{region}/2/e/#",
        "msh/2/json/#",
    ]


def parse_live_mqtt_packet(
    topic: str,
    payload_bytes_or_str: Union[bytes, str, Dict[str, Any]],
    apply_privacy_fuzz: bool = True,
) -> Optional[TelemetryNode]:
    """Parse a single Meshtastic MQTT packet into a normalized TelemetryNode."""
    decoded = decode_mqtt_payload(payload_bytes_or_str)
    if decoded is None:
        return None
    pkt, raw_str = decoded
    payload_obj, pos_obj, user_obj, device_metrics = extract_payload_blocks(pkt)
    coord = extract_normalized_coordinate(pkt, payload_obj, pos_obj, apply_privacy_fuzz=apply_privacy_fuzz)
    if coord is None:
        return None

    node_id, short_name, long_name = extract_node_identity(topic, pkt, payload_obj, user_obj)
    metrics = extract_telemetry_metrics(pkt, payload_obj, user_obj, device_metrics)
    last_heard_iso = normalize_mqtt_timestamp(pkt, payload_obj)

    try:
        return TelemetryNode(
            node_id=node_id,
            protocol="meshtastic",
            short_name=short_name,
            long_name=long_name,
            coordinate=coord,
            last_heard_iso=last_heard_iso,
            raw_payload=raw_str,
            **metrics,
        )
    except Exception:
        return None


def _open_mqtt_socket(
    broker_host: str,
    broker_port: int,
    timeout_seconds: float,
    use_tls: bool,
) -> socket.socket:
    """Open a TCP or TLS socket connection to the MQTT broker."""
    raw_sock = socket.create_connection((broker_host, int(broker_port)), timeout=timeout_seconds)
    if not use_tls:
        return raw_sock
    import ssl

    return ssl.create_default_context().wrap_socket(raw_sock, server_hostname=broker_host)


def _close_socket_quietly(sock: Optional[socket.socket]) -> None:
    """Close an open socket, logging any OS cleanup error."""
    if sock is None:
        return
    try:
        sock.close()
    except OSError as exc:
        logger.debug("Error closing MQTT socket: %s", exc)


def _parse_publish_frame(
    packet_bytes: bytes,
    varint_bytes: int,
    qos: int,
    apply_privacy_fuzz: bool,
) -> Optional[TelemetryNode]:
    """Decode one MQTT PUBLISH frame into a TelemetryNode when valid."""
    topic_str, payload_bytes = decode_publish_frame(packet_bytes, varint_bytes, qos)
    return parse_live_mqtt_packet(
        topic=topic_str,
        payload_bytes_or_str=payload_bytes,
        apply_privacy_fuzz=apply_privacy_fuzz,
    )


def _consume_mqtt_buffer(
    buf: bytearray,
    collected_nodes: List[TelemetryNode],
    apply_privacy_fuzz: bool,
) -> bytearray:
    """Consume complete MQTT packets from buffer and append parsed PUBLISH nodes."""
    while len(buf) >= 2:
        header = buf[0]
        msg_type = (header >> 4) & 0x0F
        qos = (header >> 1) & 0x03
        rem_len, varint_bytes = _decode_mqtt_varint(buf, offset=1)
        if rem_len is None or len(buf) < (total_len := 1 + varint_bytes + rem_len):
            break
        packet_bytes = bytes(buf[:total_len])
        del buf[:total_len]
        if msg_type == 3:
            try:
                if node := _parse_publish_frame(packet_bytes, varint_bytes, qos, apply_privacy_fuzz):
                    collected_nodes.append(node)
            except (ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
                logger.debug("Skipped malformed live MQTT packet: %s", exc)
    return buf


def _read_mqtt_stream_nodes(
    sock: socket.socket,
    timeout_seconds: float,
    max_packets: int,
    apply_privacy_fuzz: bool,
) -> List[TelemetryNode]:
    """Read incoming subscribed MQTT packets until timeout, EOF, or packet cap."""
    collected_nodes: List[TelemetryNode] = []
    start_time = time.time()
    buf = bytearray()
    while len(collected_nodes) < max_packets and (time.time() - start_time) < timeout_seconds:
        try:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
            buf = _consume_mqtt_buffer(buf, collected_nodes, apply_privacy_fuzz)
        except socket.timeout:
            break
        except (OSError, ValueError) as exc:
            logger.debug("MQTT stream read loop exited: %s", exc)
            break
    return collected_nodes


def _resolve_sync_options(options: Optional[BrokerSyncOptions], kwargs: Dict[str, Any]) -> BrokerSyncOptions:
    """Resolve BrokerSyncOptions from explicit options model and/or legacy keyword arguments."""
    if options is None:
        return BrokerSyncOptions(**kwargs)
    if kwargs:
        return options.model_copy(update=kwargs)
    return options


def _sync_from_broker_socket(
    opts: BrokerSyncOptions,
    effective_topics: Sequence[str],
    telemetry_cache: UnifiedTelemetryCache,
) -> Dict[str, Any]:
    """Connect to the live MQTT broker socket, subscribe, and persist received nodes."""
    try:
        sock = _open_mqtt_socket(opts.broker_host, opts.broker_port, opts.timeout_seconds, opts.use_tls)
    except (socket.timeout, OSError, ConnectionError) as err:
        logger.warning("MQTT broker unreachable at %s:%s: %s (graceful offline fallback)", opts.broker_host, opts.broker_port, err)
        return {"ok": False, "count": 0, "offline": True, "error": f"Broker unreachable at {opts.broker_host}:{opts.broker_port}: {err}"}

    collected_nodes: List[TelemetryNode] = []
    try:
        sock.settimeout(opts.timeout_seconds)
        sock.sendall(_build_mqtt_connect_packet(f"meshscout_{int(time.time())}", username=opts.username, password=opts.password))
        connack = sock.recv(4)
        if len(connack) < 4 or connack[0] != 0x20 or connack[3] != 0x00:
            return {"ok": False, "count": 0, "offline": True, "error": f"Broker rejected connection (connack: {connack.hex()})"}
        for pkt_id, top in enumerate(effective_topics, start=1):
            sock.sendall(_build_mqtt_subscribe_packet(pkt_id, top))
        collected_nodes = _read_mqtt_stream_nodes(sock, opts.timeout_seconds, opts.max_packets, opts.apply_privacy_fuzz)
    except Exception as exc:
        logger.debug("Error during MQTT live stream reading: %s", exc)
    finally:
        _close_socket_quietly(sock)

    if collected_nodes:
        telemetry_cache.bulk_upsert_nodes(collected_nodes)
    return {"ok": True, "count": len(collected_nodes), "offline": False, "error": None}


def sync_telemetry_from_broker(
    options: Optional[BrokerSyncOptions] = None,
    *,
    cache: Optional[UnifiedTelemetryCache] = None,
    packets: Optional[Sequence[Union[Dict[str, Any], str, bytes]]] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Sync live telemetry from an MQTT broker into the regional SQLite cache."""
    opts = _resolve_sync_options(options, kwargs)
    telemetry_cache = cache or UnifiedTelemetryCache(db_path=opts.db_path)
    effective_topics = list(opts.topics) if opts.topics else get_regional_mqtt_topics(opts.state_code)

    if packets is not None:
        default_topic = effective_topics[0] if effective_topics else "msh/2/json/#"
        nodes = [
            n
            for item in packets
            if (n := parse_live_mqtt_packet(topic=default_topic, payload_bytes_or_str=item, apply_privacy_fuzz=opts.apply_privacy_fuzz))
        ]
        count = telemetry_cache.bulk_upsert_nodes(nodes) if nodes else 0
        return {"ok": True, "count": count, "offline": False, "error": None}

    return _sync_from_broker_socket(opts, effective_topics, telemetry_cache)
