"""Wave 2 unit tests for frozen Pydantic v2 contracts, L2 parsers, and Core-4 AST limits."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import struct

import pytest
from pydantic import ValidationError

from meshscout.adapters._civic_feature_parser import (
    DEFAULT_CIVIC_SUPPRESSION_RADIUS_M,
    ODBL_ATTRIBUTION,
    ODBL_LICENSE,
    ODBL_SOURCE_DATASET,
    haversine_distance_m,
    is_within_suppression_radius,
    overpass_element_to_feature,
    preserve_odbl_attribution,
)
from meshscout.adapters._fcc_row_parser import (
    _update_en_owner_preference,
    dms_to_decimal_core,
    parse_ra_dat_row,
    stream_en_owners,
)
from meshscout.adapters._ised_row_parser import (
    merge_station_group,
    parse_ised_row_fields,
    resolve_ised_columns,
)
from meshscout.adapters._mqtt_packet_parser import (
    decode_mqtt_payload,
    decode_mqtt_varint,
    decode_publish_frame,
    encode_mqtt_varint,
    extract_normalized_coordinate,
)
from meshscout.adapters.mqtt_live import BrokerSyncOptions, parse_live_mqtt_packet
from meshscout.core.contracts import (
    CompositeViewshedParams,
    FabricSolveParams,
    OfflineStageParams,
    RadioConfig,
    RegionalBounds,
    SiteType,
    ViewshedEvalParams,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
ADAPTERS_DIR = REPO_ROOT / "src" / "meshscout" / "adapters"
PARSER_MODULES = (
    "_fcc_row_parser.py",
    "_ised_row_parser.py",
    "_mqtt_packet_parser.py",
    "_civic_feature_parser.py",
)


def _compute_mccabe_cc(node: ast.AST) -> int:
    """Compute McCabe cyclomatic complexity for an AST function node."""
    complexity = 1
    for child in ast.walk(node):
        if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.IfExp)):
            complexity += 1
        elif isinstance(child, ast.comprehension):
            complexity += len(child.ifs)
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
    return complexity


# ---------------------------------------------------------------------------
# 1. Frozen Pydantic v2 parameter-model immutability and validation boundaries
# ---------------------------------------------------------------------------


def test_frozen_param_models_reject_mutation() -> None:
    """Mutating any frozen Wave 2 parameter model must raise ValidationError."""
    viewshed = ViewshedEvalParams()
    composite = CompositeViewshedParams()
    fabric = FabricSolveParams()
    offline = OfflineStageParams(state_code="VT", output_dir="out")
    broker = BrokerSyncOptions()

    with pytest.raises(ValidationError):
        viewshed.num_samples = 10  # type: ignore[misc]
    with pytest.raises(ValidationError):
        composite.max_range_km = 25.0  # type: ignore[misc]
    with pytest.raises(ValidationError):
        fabric.max_rf_hops = 2  # type: ignore[misc]
    with pytest.raises(ValidationError):
        offline.dry_run = True  # type: ignore[misc]
    with pytest.raises(ValidationError):
        broker.broker_port = 8883  # type: ignore[misc]


def test_param_models_validation_boundaries() -> None:
    """Invalid types, missing required fields, and extra fields are rejected."""
    with pytest.raises(ValidationError):
        ViewshedEvalParams(radio=RadioConfig(frequency_mhz=-10.0))
    with pytest.raises(ValidationError):
        ViewshedEvalParams(num_samples="bad_int")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        CompositeViewshedParams(num_radials="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        CompositeViewshedParams(radio_config=RadioConfig(cable_loss_db=-0.5))

    with pytest.raises(ValidationError):
        FabricSolveParams(max_rf_hops="five")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        FabricSolveParams(trunk_radio=RadioConfig(frequency_mhz=0.0))

    with pytest.raises(ValidationError):
        OfflineStageParams()  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        OfflineStageParams(state_code=123, output_dir="out")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        OfflineStageParams(state_code="VT", output_dir="out", min_zoom="bad")  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        BrokerSyncOptions(unknown_extra_field=True)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        BrokerSyncOptions(broker_port="not_a_port")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 2. L2 row / packet / feature parser edge cases and malformed inputs
# ---------------------------------------------------------------------------


def test_fcc_dms_conversion_edge_cases() -> None:
    """Verify DMS tokenization, hemisphere sign rules, and out-of-bounds rejection."""
    assert dms_to_decimal_core("44-28-30N") == pytest.approx(44.475, abs=1e-6)
    assert dms_to_decimal_core("-73-12-00") == pytest.approx(-73.2, abs=1e-6)
    assert dms_to_decimal_core("-73.2121") == pytest.approx(-73.2121, abs=1e-6)
    assert dms_to_decimal_core(44, 30, 0, "N") == pytest.approx(44.5, abs=1e-6)

    for bad_input in ("", "   ", "44-60-00N", "44-00-60N", "91-00-00N", "181-00-00W", "-44-00-00N"):
        with pytest.raises(ValueError):
            dms_to_decimal_core(bad_input)

    with pytest.raises(ValueError):
        dms_to_decimal_core("44-00-00N", "S")
    with pytest.raises(ValueError):
        dms_to_decimal_core(None)


def test_fcc_en_owner_preference_o_over_r(tmp_path: Path) -> None:
    """EN.dat parsing prefers entity type 'O' (Owner) over 'R' regardless of order."""
    owners: dict[str, tuple[str, str, str]] = {}
    owner_types: dict[str, str] = {}

    _update_en_owner_preference(owners, owner_types, ("1001", ""), "R", ("Registrant Co", "Burlington", "VT"))
    _update_en_owner_preference(owners, owner_types, ("1001", ""), "O", ("Actual Owner LLC", "Montpelier", "VT"))
    _update_en_owner_preference(owners, owner_types, ("1001", ""), "R", ("Later Registrant", "Stowe", "VT"))
    assert owners["1001"] == ("Actual Owner LLC", "Montpelier", "VT")

    en_file = tmp_path / "EN.dat"
    row_r = ["EN"] + [""] * 21
    row_r[3], row_r[5], row_r[9], row_r[20], row_r[21] = "2002", "R", "Rep Corp", "Essex", "VT"
    row_o = ["EN"] + [""] * 21
    row_o[3], row_o[5], row_o[9], row_o[20], row_o[21] = "2002", "O", "Tower Owner Inc", "Waterbury", "VT"
    en_file.write_text("\n".join(["# comment", "|".join(row_r), "|".join(row_o)]), encoding="utf-8")

    streamed = stream_en_owners(en_file)
    assert streamed["2002"] == ("Tower Owner Inc", "Waterbury", "VT")


def test_fcc_ra_dat_meter_native_preservation_and_filter() -> None:
    """RA.dat preserves native meters (>=15m AGL) without feet-to-meter scaling."""
    coords = {"REG1": (44.49, -73.11), "REG2": (44.50, -73.12), "REG3": (44.51, -73.13)}

    def _make_ra_row(reg: str, status: str, h28: str, elev29: str, h30: str) -> str:
        cols = [""] * 33
        cols[0] = "RA"
        cols[3] = reg
        cols[8] = status
        cols[24] = "Burlington"
        cols[25] = "VT"
        cols[28] = h28
        cols[29] = elev29
        cols[30] = h30
        cols[32] = "TOWER"
        return "|".join(cols)

    seen: set[str] = set()
    parsed = parse_ra_dat_row(_make_ra_row("REG1", "C", "40.0", "312.4", "50.0"), coords, seen, None)
    assert parsed is not None
    assert parsed["mast_height_m"] == 50.0
    assert parsed["coord"].elevation_m == 312.4

    # Fallback to Col 28 when Col 30 is empty; 15.0m boundary is accepted
    parsed_b = parse_ra_dat_row(_make_ra_row("REG2", "CONSTRUCTED", "15.0", "100.0", ""), coords, seen, None)
    assert parsed_b is not None
    assert parsed_b["mast_height_m"] == 15.0

    # < 15.0m AGL or non-constructed status is filtered out
    assert parse_ra_dat_row(_make_ra_row("REG3", "C", "14.9", "100.0", ""), coords, seen, None) is None
    assert parse_ra_dat_row(_make_ra_row("REG3", "D", "50.0", "100.0", "50.0"), coords, seen, None) is None


def test_ised_tafl_61_col_malformed_rows_and_collapse_idempotence() -> None:
    """61-column TAFL handles malformed rows safely and 1-arcsecond collapse is idempotent."""
    tafl_header_probe = ["TX"] + [""] * 60
    cols, has_header = resolve_ised_columns(tafl_header_probe)
    assert has_header is False
    assert (cols.lat_idx, cols.lon_idx, cols.elev_idx, cols.height_idx) == (40, 41, 42, 43)

    bounds = RegionalBounds(name="QC-VT", min_lat=44.0, max_lat=46.0, min_lon=-74.0, max_lon=-72.0)
    assert parse_ised_row_fields([], cols, 1, bounds) is None
    assert parse_ised_row_fields(["# comment"], cols, 2, bounds) is None
    assert parse_ised_row_fields(["TX", "short"], cols, 3, bounds) is None

    bad_lat_row = ["TX"] + [""] * 60
    bad_lat_row[40], bad_lat_row[41] = "not_a_lat", "-73.0"
    assert parse_ised_row_fields(bad_lat_row, cols, 4, bounds) is None

    valid_row = ["TX"] + [""] * 60
    valid_row[2], valid_row[31], valid_row[39] = "STN1", "Mont Royal", "QC"
    valid_row[40], valid_row[41] = "45.5000", "73.5800"  # positive lon normalized to West
    valid_row[42], valid_row[43], valid_row[54] = "bad_elev", "bad_h", "Bell"

    parsed = parse_ised_row_fields(valid_row, cols, 5, bounds)
    assert parsed is not None
    assert parsed["lon"] == pytest.approx(-73.58)
    assert parsed["elev_m"] == 0.0
    assert parsed["mast_height_m"] == 5.0

    groups: dict = {}
    merge_station_group(groups, parsed, lambda _: SiteType.COMMUNICATIONS_TOWER, lambda *_: "Commercial")
    merge_station_group(groups, parsed, lambda _: SiteType.COMMUNICATIONS_TOWER, lambda *_: "Commercial")
    assert len(groups) == 1
    only_group = next(iter(groups.values()))
    assert only_group.licensees == ["Bell"]
    assert only_group.max_mast_height_m == 5.0


def test_mqtt_varint_roundtrip_and_malformed_publish_frames() -> None:
    """MQTT varint round-trips boundary values and malformed/truncated frames fail safely."""
    for val in (0, 127, 128, 16383, 16384, 2097151, 2097152, 268435455):
        encoded = encode_mqtt_varint(val)
        decoded, consumed = decode_mqtt_varint(b"\x30" + encoded, offset=1)
        assert decoded == val
        assert consumed == len(encoded)

    assert decode_mqtt_varint(b"\x30", offset=1) == (None, 0)
    with pytest.raises(ValueError):
        decode_mqtt_varint(b"\x30\x80\x80\x80\x80\x01", offset=1)

    assert decode_mqtt_payload(b"{truncated") is None
    assert decode_mqtt_payload("[1, 2, 3]") is None
    assert extract_normalized_coordinate({"lat": 0.0, "lon": 0.0}, {}, {}) is None
    assert extract_normalized_coordinate({"lat": 95.0, "lon": -73.0}, {}, {}) is None

    # Valid QoS 0 publish frame with truncated JSON payload -> returns None safely
    topic = b"msh/US/VT/2/json/!12345678"
    bad_payload = b'{"lat": 44.5, "lon":'
    body = struct.pack(">H", len(topic)) + topic + bad_payload
    varint = encode_mqtt_varint(len(body))
    frame = bytes([0x30]) + varint + body
    topic_str, payload_bytes = decode_publish_frame(frame, len(varint), qos=0)
    assert topic_str == "msh/US/VT/2/json/!12345678"
    assert parse_live_mqtt_packet(topic_str, payload_bytes) is None

    # Valid JSON payload decodes cleanly when not truncated
    good_payload = json.dumps({"from": 0x12345678, "lat": 44.49, "lon": -73.11}).encode("utf-8")
    node = parse_live_mqtt_packet(topic_str, good_payload, apply_privacy_fuzz=False)
    assert node is not None
    assert node.node_id == "!12345678"


def test_civic_suppression_odbl_and_malformed_overpass() -> None:
    """Verify 50m suppression boundary, ODbL 1.0 preservation, and malformed Overpass skip."""
    base_lat, base_lon = 44.4906, -73.1112
    near_lat = base_lat + 0.00027  # ~30m north (< 50m)
    far_lat = base_lat + 0.00054   # ~60m north (> 50m)

    assert haversine_distance_m(base_lat, base_lon, near_lat, base_lon) < DEFAULT_CIVIC_SUPPRESSION_RADIUS_M
    assert haversine_distance_m(base_lat, base_lon, far_lat, base_lon) > DEFAULT_CIVIC_SUPPRESSION_RADIUS_M
    assert is_within_suppression_radius(near_lat, base_lon, [(base_lat, base_lon)]) is True
    assert is_within_suppression_radius(far_lat, base_lon, [(base_lat, base_lon)]) is False

    preserved = preserve_odbl_attribution({"name": "Water Tower", "license": "MIT"})
    assert preserved["source_dataset"] == ODBL_SOURCE_DATASET
    assert preserved["license"] == ODBL_LICENSE
    assert preserved["attribution"] == ODBL_ATTRIBUTION

    feat = overpass_element_to_feature(
        {"type": "node", "id": 42, "lat": base_lat, "lon": base_lon, "tags": {"man_made": "water_tower"}},
        region_code="vt",
    )
    assert feat is not None
    assert feat["properties"]["license"] == ODBL_LICENSE
    assert feat["properties"]["attribution"] == ODBL_ATTRIBUTION

    for bad_elem in (None, "bad", {}, {"lat": "bad", "lon": -73.0}, {"lat": 91.0, "lon": 0.0}, {"center": "bad"}):
        assert overpass_element_to_feature(bad_elem) is None  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 3. Core-4 AST unit limit check (LOC <= 60, CC <= 15) on 4 new parser modules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module_name", PARSER_MODULES)
def test_core4_ast_unit_limits_on_new_parsers(module_name: str) -> None:
    """Every function in the 4 new L2 parser modules must satisfy LOC <= 60 and CC <= 15."""
    path = ADAPTERS_DIR / module_name
    assert path.exists(), f"Missing parser module: {path}"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assert node.end_lineno is not None
            loc = node.end_lineno - node.lineno + 1
            cc = _compute_mccabe_cc(node)
            if loc > 60 or cc > 15:
                violations.append(f"{node.name}: LOC={loc}, CC={cc}")

    assert not violations, f"Core-4 AST limit violations in {module_name}: {violations}"
