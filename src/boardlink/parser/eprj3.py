"""Deterministic `.eprj3` folder-project parser (schematic + PCB + local subcircuit)."""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from boardlink.models import (
    Board,
    Connector,
    ConnectorSpec,
    LayerSide,
    PadGeometry,
    Pin,
)
from boardlink.parser.stream import DocumentBlock, parse_record_stream

MIL_TO_MM = 0.0254

_CONNECTOR_REF_RE = re.compile(r"^(J|CN|CON|HDR|FPC|USB|P|H|X|TB|JP)\d+$", re.IGNORECASE)
_NON_CONNECTOR_REF_RE = re.compile(
    r"^(R|RN|C|L|FB|D|LED|Q|U|IC|Y|SW|K|TP|MH|FID|TVS|ESD|F)\d+$", re.IGNORECASE
)
_CONNECTOR_KW = (
    "hdr-",
    "header",
    "pinheader",
    "fpc",
    "ffc",
    "conn-",
    "connector",
    "usb-",
    "type-c",
    "socket",
    "terminal",
    "连接器",
    "排针",
    "排母",
    "端子",
)
_PASSIVE_REF_RE = re.compile(r"^(R|RN|C|L|FB|D|TVS|ESD|F)\d+$", re.IGNORECASE)
_SHIELD_PIN_LABELS = {"0", "S1", "S2", "S3", "S4", "SH", "SHIELD", "M1", "M2", "MH1", "MH2", "MP1", "MP2"}


def _as_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


@dataclass(frozen=True)
class SymbolPinInfo:
    """Schematic symbol pin metadata extracted from embedded SYMBOL docs."""

    pin_number: str
    pin_name: str = ""
    pin_type: str = "Undefined"


@dataclass
class ComponentRecord:
    """Unified schematic + PCB component representation."""

    refdes: str
    device_name: str = ""
    value: str = ""
    footprint: str = ""
    tags: list[str] = field(default_factory=list)
    properties: dict[str, str] = field(default_factory=dict)
    symbol_pins: dict[str, SymbolPinInfo] = field(default_factory=dict)
    # PCB fields (populated when PCB data exists)
    pcb_id: str | None = None
    layer: LayerSide | None = None
    x_mm: float | None = None
    y_mm: float | None = None
    rotation_deg: float | None = None
    pitch_mm: float | None = None
    pads: list[PadGeometry] = field(default_factory=list)

    @property
    def has_pcb(self) -> bool:
        return self.pcb_id is not None and self.layer is not None

    @property
    def is_connector(self) -> bool:
        if _CONNECTOR_REF_RE.match(self.refdes):
            return True
        if _NON_CONNECTOR_REF_RE.match(self.refdes):
            return False
        haystack = " ".join(
            [self.device_name, self.footprint, *self.tags]
        ).lower()
        return any(kw in haystack for kw in _CONNECTOR_KW)

    @property
    def is_two_pin_passive(self) -> bool:
        return bool(_PASSIVE_REF_RE.match(self.refdes)) and len(self.pin_nets()) <= 2

    def pin_nets(self) -> dict[str, str]:
        """Return `{pin_number: net_name}` from PCB pads."""
        mapping: dict[str, str] = {}
        for pad in self.pads:
            if pad.pin_number and pad.net_name:
                mapping[pad.pin_number] = pad.net_name
        return mapping

    def to_connector(self) -> Connector:
        """Convert this component to the strongly typed `Connector` model."""
        grouped_pads: dict[str, list[PadGeometry]] = {}
        for pad in self.pads:
            grouped_pads.setdefault(pad.pin_number, []).append(pad)

        ordered_pin_nums = list(grouped_pads.keys())
        for sp_num in self.symbol_pins:
            if sp_num not in grouped_pads:
                ordered_pin_nums.append(sp_num)

        pins: list[Pin] = []
        for pin_num in ordered_pin_nums:
            pad_list = grouped_pads.get(pin_num, [])
            sym_pin = self.symbol_pins.get(pin_num)
            first_pad = pad_list[0] if pad_list else None
            net_name = next((p.net_name for p in pad_list if p.net_name), "")
            pins.append(
                Pin(
                    pin_number=pin_num,
                    pin_name=sym_pin.pin_name if sym_pin else (first_pad.pin_name if first_pad else ""),
                    pin_type=sym_pin.pin_type if sym_pin else "Undefined",
                    net_name=net_name,
                    x_mm=first_pad.x_mm if first_pad else None,
                    y_mm=first_pad.y_mm if first_pad else None,
                    layer=first_pad.layer if first_pad else self.layer,
                    pads=pad_list,
                )
            )

        return Connector(
            refdes=self.refdes,
            device_name=self.device_name,
            footprint=self.footprint,
            layer=self.layer,
            x_mm=self.x_mm,
            y_mm=self.y_mm,
            rotation_deg=self.rotation_deg,
            pitch_mm=self.pitch_mm,
            pins=pins,
            pads=list(self.pads),
        )

    def to_connector_spec(self, board_name: str) -> ConnectorSpec:
        """Convert this component to a `ConnectorSpec` for geometry & rules layers."""
        if not self.has_pcb or self.layer is None or self.rotation_deg is None:
            raise ValueError(
                f"Component {self.refdes} on board {board_name!r} has no PCB placement data."
            )
        return ConnectorSpec(
            board_name=board_name,
            refdes=self.refdes,
            footprint=self.footprint,
            layer=self.layer,
            rotation_deg=self.rotation_deg,
            pitch_mm=self.pitch_mm,
            pads=list(self.pads),
        )


@dataclass(frozen=True)
class NetEndpoint:
    """A component pin connected to a board net, with passive peer-net summary."""

    refdes: str
    pin_number: str
    pin_name: str
    pin_type: str
    device_name: str
    value: str
    footprint: str
    other_pin_nets: tuple[str, ...] = ()


@dataclass
class ParsedBoard:
    """Complete deterministic snapshot of one `.eprj3` project."""

    name: str
    project_root: Path
    manifest_path: Path
    schematic_files: list[Path] = field(default_factory=list)
    pcb_files: list[Path] = field(default_factory=list)
    components: dict[str, ComponentRecord] = field(default_factory=dict)
    nets: dict[str, list[NetEndpoint]] = field(default_factory=dict)
    pad_net_count: int = 0

    def validate_pcb_netlist(self) -> None:
        """Ensure `.epcb2` and `PAD_NET` records exist (no `.esch2` wire topology fallback)."""
        if not self.pcb_files:
            raise ValueError(
                f"工程 '{self.name}'（{self.project_root}）缺失 .epcb2 PCB 文件。"
                "BoardLink 确定性依赖 PCB 焊盘坐标与 PAD_NET 网表，请先在嘉立创 EDA 中将原理图更新到 PCB 并保存。"
            )
        if self.pad_net_count == 0 and not self.nets:
            raise ValueError(
                f"工程 '{self.name}' 的 .epcb2 中缺失 PAD_NET 网表记录。"
                "BoardLink 不做 .esch2 导线拓扑猜测，请先在嘉立创 EDA 中执行“设计 -> 原理图更新到 PCB”并保存工程。"
            )

    def get_component(self, refdes: str) -> ComponentRecord:
        if refdes not in self.components:
            available = ", ".join(sorted(self.components))
            raise KeyError(
                f"Component {refdes!r} not found in board {self.name!r}. "
                f"Available: {available}"
            )
        return self.components[refdes]

    def connectors(self) -> list[ComponentRecord]:
        return [
            self.components[k]
            for k in sorted(self.components)
            if self.components[k].is_connector
        ]

    def to_board(self) -> Board:
        """Build the strongly typed `Board` view containing all detected connectors."""
        return Board(
            name=self.name,
            project_path=str(self.project_root),
            schematic_files=[
                str(p.relative_to(self.project_root)).replace("\\", "/")
                for p in self.schematic_files
            ],
            pcb_files=[
                str(p.relative_to(self.project_root)).replace("\\", "/")
                for p in self.pcb_files
            ],
            component_count=len(self.components),
            net_count=len(self.nets),
            connectors=[c.to_connector() for c in self.connectors()],
        )

    def extract_pin_context(self, refdes: str, pin_number: str) -> dict[str, Any]:
        """Extract local subcircuit context for one connector pin (peer ICs, pull-ups, etc.)."""
        comp = self.get_component(refdes)
        matching_pads = [p for p in comp.pads if p.pin_number == str(pin_number)]
        net_name = next((p.net_name for p in matching_pads if p.net_name), "")
        sym_pin = comp.symbol_pins.get(str(pin_number))

        peers: list[dict[str, Any]] = []
        if net_name and net_name in self.nets:
            for ep in self.nets[net_name]:
                if ep.refdes == refdes and ep.pin_number == str(pin_number):
                    continue
                peers.append(asdict(ep))

        return {
            "board": self.name,
            "refdes": refdes,
            "pin_number": str(pin_number),
            "pin_name": sym_pin.pin_name if sym_pin else "",
            "pin_type": sym_pin.pin_type if sym_pin else "Undefined",
            "net_name": net_name,
            "peer_endpoints": peers,
        }

    def to_summary_dict(self, connectors_only: bool = False) -> dict[str, Any]:
        comps = self.connectors() if connectors_only else [
            self.components[k] for k in sorted(self.components)
        ]
        return {
            "board_name": self.name,
            "project_root": str(self.project_root),
            "schematic_files": [str(p.relative_to(self.project_root)) for p in self.schematic_files],
            "pcb_files": [str(p.relative_to(self.project_root)) for p in self.pcb_files],
            "component_count": len(self.components),
            "net_count": len(self.nets),
            "components": [
                {
                    "refdes": c.refdes,
                    "device_name": c.device_name,
                    "value": c.value,
                    "footprint": c.footprint,
                    "is_connector": c.is_connector,
                    "layer": c.layer.value if c.layer else None,
                    "x_mm": round(c.x_mm, 4) if c.x_mm is not None else None,
                    "y_mm": round(c.y_mm, 4) if c.y_mm is not None else None,
                    "rotation_deg": c.rotation_deg,
                    "pitch_mm": round(c.pitch_mm, 4) if c.pitch_mm is not None else None,
                    "pad_count": len(c.pads),
                    "pads": [
                        {
                            "pin": p.pin_number,
                            "pin_name": p.pin_name,
                            "net": p.net_name,
                            "x_mm": round(p.x_mm, 4),
                            "y_mm": round(p.y_mm, 4),
                            "layer": p.layer.value,
                        }
                        for p in c.pads
                    ],
                }
                for c in comps
            ],
        }


def _safe_json_name(raw: Any) -> str:
    """Decode EasyEDA Pro wire-format attrs value like `'{\"name\":\"R0603\",...}'`."""
    if not raw:
        return ""
    if isinstance(raw, dict):
        return str(raw.get("name", ""))
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("{"):
            try:
                obj = json.loads(text)
                if isinstance(obj, dict):
                    return str(obj.get("name", ""))
            except json.JSONDecodeError:
                return text
        return text
    return str(raw)


def _transform_pad_to_board_mm(
    local_x_mil: float,
    local_y_mil: float,
    comp_x_mil: float,
    comp_y_mil: float,
    comp_angle_deg: float,
    comp_layer: LayerSide,
) -> tuple[float, float]:
    """Transform footprint-local pad coords (mil) to board-level coords (mm).

    Coordinate conventions verified against JLCEDA Pro v4.1.126:
    - Units: 1 mil = 0.0254 mm, right-handed Cartesian (X right, Y up).
    - Rotation: `comp_angle_deg` is counter-clockwise positive.
    - Bottom-layer placement: mirrors local X (`x -> -x`) before CCW rotation.
    """
    lx = -local_x_mil if comp_layer == LayerSide.BOTTOM else local_x_mil
    ly = local_y_mil

    rad = math.radians(comp_angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    rx = lx * cos_a - ly * sin_a
    ry = lx * sin_a + ly * cos_a

    bx_mm = (comp_x_mil + rx) * MIL_TO_MM
    by_mm = (comp_y_mil + ry) * MIL_TO_MM
    return bx_mm, by_mm


def _estimate_pitch_mm(pads: list[PadGeometry]) -> float | None:
    """Estimate nominal connector pad pitch (mm) from signal pads' nearest-neighbor distances."""
    # Group unique pad coordinates by pin number, ignoring common shield/mechanical labels
    non_shield: list[PadGeometry] = [
        p
        for p in pads
        if p.pin_number.strip() and p.pin_number.strip().upper() not in _SHIELD_PIN_LABELS
    ]
    candidates = non_shield if len(non_shield) >= 2 else pads

    # Deduplicate by pin_number (keep first pad per unique pin number)
    by_pin: dict[str, PadGeometry] = {}
    for pad in candidates:
        pin = pad.pin_number.strip()
        if pin and pin not in by_pin:
            by_pin[pin] = pad

    numeric_pads = [p for pin, p in by_pin.items() if pin.isdigit()]
    pool = numeric_pads if len(numeric_pads) >= 2 else list(by_pin.values())

    # Prefer connected signal pads to filter out unconnected mechanical mounting tabs
    connected_pool = [p for p in pool if p.net_name]
    if len(connected_pool) >= 2:
        pool = connected_pool

    pts = [(p.x_mm, p.y_mm) for p in pool]
    if len(pts) < 2:
        return None

    nn_dists: list[float] = []
    for i, (x1, y1) in enumerate(pts):
        best = float("inf")
        for j, (x2, y2) in enumerate(pts):
            if i == j:
                continue
            d = math.hypot(x2 - x1, y2 - y1)
            if d > 0.05 and d < best:
                best = d
        if best < float("inf"):
            nn_dists.append(best)

    if not nn_dists:
        return None

    # Cluster nearest-neighbor distances within 0.08 mm tolerance and pick dominant cluster
    nn_dists.sort()
    clusters: list[list[float]] = []
    for d in nn_dists:
        if clusters and abs(d - clusters[-1][0]) <= 0.08:
            clusters[-1].append(d)
        else:
            clusters.append([d])
    best_cluster = max(clusters, key=lambda c: (len(c), -sum(c) / len(c)))
    return round(sum(best_cluster) / len(best_cluster), 3)


def _layer_id_to_side(layer_id: Any) -> LayerSide:
    if int(layer_id) == 2:
        return LayerSide.BOTTOM
    return LayerSide.TOP


def _resolve_project_paths(project_path: str | Path) -> tuple[Path, Path]:
    p = Path(project_path).resolve()
    if p.is_file() and p.suffix.lower() == ".eprj3":
        return p.parent, p
    if p.is_dir():
        manifests = sorted(p.glob("*.eprj3"))
        if not manifests:
            raise FileNotFoundError(
                f"No `.eprj3` manifest file found inside directory: {p}"
            )
        return p, manifests[0]
    raise FileNotFoundError(
        f"Expected an `.eprj3` project folder or `.eprj3` manifest file, got: {p}"
    )


def _extract_symbol_pins(symbol_blocks: dict[str, DocumentBlock]) -> dict[str, dict[str, SymbolPinInfo]]:
    """Map `symbol_uuid -> {pin_number: SymbolPinInfo}`."""
    result: dict[str, dict[str, SymbolPinInfo]] = {}
    for sym_uuid, block in symbol_blocks.items():
        pin_attrs: dict[str, dict[str, str]] = {}
        for _aid, adata in block.records_of_type("ATTR"):
            parent_id = _as_str(adata.get("parentId"))
            key = _as_str(adata.get("key"))
            if parent_id and key:
                pin_attrs.setdefault(parent_id, {})[key] = _as_str(adata.get("value"))

        pins: dict[str, SymbolPinInfo] = {}
        for pin_id, _pdata in block.records_of_type("PIN"):
            attrs = pin_attrs.get(pin_id, {})
            pin_num = attrs.get("Pin Number", "")
            if not pin_num:
                continue
            pins[pin_num] = SymbolPinInfo(
                pin_number=pin_num,
                pin_name=attrs.get("Pin Name", ""),
                pin_type=attrs.get("Pin Type", "") or "Undefined",
            )
        result[sym_uuid] = pins
    return result


def _parse_schematics(
    sch_files: list[Path], components: dict[str, ComponentRecord]
) -> None:
    for sch_file in sch_files:
        blocks = parse_record_stream(sch_file)
        symbol_blocks = {b.uuid: b for b in blocks if b.doc_type == "SYMBOL"}
        device_blocks = {b.uuid: b for b in blocks if b.doc_type == "DEVICE"}
        symbol_pin_map = _extract_symbol_pins(symbol_blocks)

        for page in blocks:
            if page.doc_type != "SCH_PAGE":
                continue

            attrs_by_parent: dict[str, dict[str, str]] = {}
            for _aid, adata in page.records_of_type("ATTR"):
                parent_id = _as_str(adata.get("parentId"))
                key = _as_str(adata.get("key"))
                if parent_id and key:
                    attrs_by_parent.setdefault(parent_id, {})[key] = _as_str(
                        adata.get("value")
                    )

            for comp_id, cdata in page.records_of_type("COMPONENT"):
                cattrs = attrs_by_parent.get(comp_id, {})
                refdes = cattrs.get("Designator", "")
                if not refdes or refdes.endswith("?"):
                    # Skip net flags / power ports / unannotated graphic symbols
                    continue

                wire_attrs = cdata.get("attrs") or {}
                device_uuid = cattrs.get("Device", "")
                symbol_uuid = cattrs.get("Symbol", "")
                device_meta = device_blocks[device_uuid].meta if device_uuid in device_blocks else {}

                device_name = (
                    _safe_json_name(wire_attrs.get("DeviceName"))
                    or _as_str(device_meta.get("title"))
                    or cattrs.get("Name", "")
                )
                footprint_name = (
                    _safe_json_name(wire_attrs.get("FootprintName"))
                    or cattrs.get("FootprintName", "")
                )
                value = (
                    cattrs.get("Value")
                    or cattrs.get("Name")
                    or cattrs.get("Manufacturer Part")
                    or ""
                )
                tags = [_as_str(t) for t in (device_meta.get("tags") or []) if _as_str(t)]

                rec = components.get(refdes)
                if rec is None:
                    rec = ComponentRecord(refdes=refdes)
                    components[refdes] = rec

                if device_name and not rec.device_name:
                    rec.device_name = device_name
                if value and not rec.value:
                    rec.value = value
                if footprint_name and not rec.footprint:
                    rec.footprint = footprint_name
                if tags:
                    rec.tags = sorted(set(rec.tags) | set(tags))
                rec.properties.update(
                    {
                        k: v
                        for k, v in cattrs.items()
                        if k not in ("Symbol", "Footprint", "Device") and v != ""
                    }
                )
                if symbol_uuid in symbol_pin_map:
                    rec.symbol_pins.update(symbol_pin_map[symbol_uuid])


def _parse_pcbs(pcb_files: list[Path], components: dict[str, ComponentRecord]) -> int:
    pad_net_count = 0
    for pcb_file in pcb_files:
        blocks = parse_record_stream(pcb_file)
        footprint_blocks = {b.uuid: b for b in blocks if b.doc_type == "FOOTPRINT"}

        for pcb_block in blocks:
            if pcb_block.doc_type != "PCB":
                continue

            attrs_by_parent: dict[str, dict[str, str]] = {}
            for _aid, adata in pcb_block.records_of_type("ATTR"):
                parent_id = _as_str(adata.get("parentId"))
                key = _as_str(adata.get("key"))
                if parent_id and key:
                    attrs_by_parent.setdefault(parent_id, {})[key] = _as_str(
                        adata.get("value")
                    )

            # Map (comp_id, pad_id) and (comp_id, pad_num) -> net name
            pad_net_by_id: dict[tuple[str, str], str] = {}
            pad_net_by_num: dict[tuple[str, str], str] = {}
            for pn_id, pn_data in pcb_block.records_of_type("PAD_NET"):
                try:
                    arr = json.loads(pn_id)
                except json.JSONDecodeError:
                    continue
                if isinstance(arr, list) and len(arr) >= 4:
                    comp_id_ref = _as_str(arr[1])
                    pad_num_ref = _as_str(arr[2])
                    pad_local_id = _as_str(arr[3])
                    net_val = _as_str(pn_data.get("padNet"))
                    pad_net_by_id[(comp_id_ref, pad_local_id)] = net_val
                    pad_net_count += 1
                    if net_val:
                        pad_net_by_num[(comp_id_ref, pad_num_ref)] = net_val

            for comp_id, cdata in pcb_block.records_of_type("COMPONENT"):
                cattrs = attrs_by_parent.get(comp_id, {})
                refdes = cattrs.get("Designator", "")
                if not refdes:
                    continue

                rec = components.get(refdes)
                if rec is None:
                    rec = ComponentRecord(refdes=refdes)
                    components[refdes] = rec

                wire_attrs = cdata.get("attrs") or {}
                fp_uuid = cattrs.get("Footprint", "")
                fp_block = footprint_blocks.get(fp_uuid)
                fp_title = _as_str(fp_block.meta.get("title")) if fp_block else ""
                if fp_title:
                    rec.footprint = fp_title
                elif not rec.footprint:
                    rec.footprint = _safe_json_name(wire_attrs.get("FootprintName"))
                if not rec.device_name:
                    rec.device_name = _safe_json_name(wire_attrs.get("DeviceName"))

                comp_layer = _layer_id_to_side(cdata.get("layerId", 1))
                comp_x_mil = float(cdata.get("x", 0.0))
                comp_y_mil = float(cdata.get("y", 0.0))
                comp_angle_deg = float(cdata.get("angle", 0.0))

                rec.pcb_id = comp_id
                rec.layer = comp_layer
                rec.x_mm = comp_x_mil * MIL_TO_MM
                rec.y_mm = comp_y_mil * MIL_TO_MM
                rec.rotation_deg = comp_angle_deg

                pads: list[PadGeometry] = []
                if fp_block is not None:
                    for pad_local_id, pdata in fp_block.records_of_type("PAD"):
                        pad_num = _as_str(pdata.get("num"))
                        lx = float(pdata.get("centerX", 0.0))
                        ly = float(pdata.get("centerY", 0.0))
                        bx_mm, by_mm = _transform_pad_to_board_mm(
                            lx, ly, comp_x_mil, comp_y_mil, comp_angle_deg, comp_layer
                        )
                        net_name = (
                            pad_net_by_id.get((comp_id, pad_local_id))
                            or pad_net_by_num.get((comp_id, pad_num))
                            or _as_str(pdata.get("netName"))
                        )
                        sym_pin = rec.symbol_pins.get(pad_num)
                        pads.append(
                            PadGeometry(
                                pin_number=pad_num,
                                x_mm=bx_mm,
                                y_mm=by_mm,
                                layer=comp_layer,
                                net_name=net_name,
                                pin_name=sym_pin.pin_name if sym_pin else "",
                                pad_id=pad_local_id,
                                local_x_mm=lx * MIL_TO_MM,
                                local_y_mm=ly * MIL_TO_MM,
                                pad_layer_id=int(pdata.get("layerId", 1)),
                            )
                        )

                pads.sort(
                    key=lambda p: (
                        0 if p.pin_number.isdigit() else 1,
                        int(p.pin_number) if p.pin_number.isdigit() else 0,
                        p.pin_number,
                    )
                )
                rec.pads = pads
                rec.pitch_mm = _estimate_pitch_mm(pads)
    return pad_net_count


def _build_net_index(components: dict[str, ComponentRecord]) -> dict[str, list[NetEndpoint]]:
    nets: dict[str, list[NetEndpoint]] = {}
    for refdes in sorted(components):
        comp = components[refdes]
        pin_to_net = comp.pin_nets()
        seen_pin_net: set[tuple[str, str]] = set()
        for pad in comp.pads:
            if not pad.net_name:
                continue
            dedup_key = (pad.pin_number, pad.net_name)
            if dedup_key in seen_pin_net:
                continue
            seen_pin_net.add(dedup_key)

            sym_pin = comp.symbol_pins.get(pad.pin_number)
            other_nets: tuple[str, ...] = ()
            if comp.is_two_pin_passive:
                other_nets = tuple(
                    sorted(
                        {
                            n
                            for pnum, n in pin_to_net.items()
                            if pnum != pad.pin_number and n
                        }
                    )
                )

            nets.setdefault(pad.net_name, []).append(
                NetEndpoint(
                    refdes=comp.refdes,
                    pin_number=pad.pin_number,
                    pin_name=sym_pin.pin_name if sym_pin else "",
                    pin_type=sym_pin.pin_type if sym_pin else "Undefined",
                    device_name=comp.device_name,
                    value=comp.value,
                    footprint=comp.footprint,
                    other_pin_nets=other_nets,
                )
            )
    return nets


def list_eprj3_boards(project_path: str | Path) -> list[str]:
    """Return sorted sub-board titles defined in an `.eprj3` manifest's `profile.boards`."""
    _project_root, manifest_path = _resolve_project_paths(project_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    profile = manifest.get("profile") or {}
    boards = profile.get("boards") or {}
    if not isinstance(boards, dict) or not boards:
        return []

    items: list[tuple[int, str]] = []
    for entry in boards.values():
        if not isinstance(entry, dict):
            continue
        title = _as_str(entry.get("title"))
        if not title:
            continue
        z_raw = entry.get("zIndex")
        z_idx = int(z_raw) if isinstance(z_raw, (int, float)) else 0
        items.append((z_idx, title))

    items.sort(key=lambda item: (item[0], item[1]))
    return [title for _z, title in items]


def _resolve_board_files(
    project_root: Path,
    manifest: dict[str, Any],
    board_name: str,
) -> tuple[str, list[Path], list[Path]]:
    """Resolve schematic and PCB files belonging to a named sub-board inside one `.eprj3`."""
    project_name = str(manifest.get("name") or project_root.name)
    profile = manifest.get("profile") or {}
    boards = profile.get("boards") or {}
    if not isinstance(boards, dict) or not boards:
        raise ValueError(f"工程 '{project_name}' 中未定义多子板信息 (profile.boards)。")

    target = board_name.strip()
    matched: list[tuple[str, str]] = []
    available: list[str] = []

    for key, entry in boards.items():
        if not isinstance(entry, dict):
            continue
        buuid = _as_str(entry.get("uuid")) or _as_str(key)
        title = _as_str(entry.get("title")) or buuid
        available.append(title)
        if target in (title, buuid, _as_str(key)):
            matched.append((buuid, title))

    if not matched:
        lowered = target.lower()
        for key, entry in boards.items():
            if not isinstance(entry, dict):
                continue
            buuid = _as_str(entry.get("uuid")) or _as_str(key)
            title = _as_str(entry.get("title")) or buuid
            if title.lower() == lowered:
                matched.append((buuid, title))

    if not matched:
        raise ValueError(
            f"工程 '{project_name}' 中未找到名为 {board_name!r} 的子板。"
            f"可用子板: {', '.join(available) or '无'}"
        )
    if len(matched) > 1:
        raise ValueError(
            f"工程 '{project_name}' 中存在多个匹配 {board_name!r} 的子板: "
            f"{', '.join(t for _, t in matched)}"
        )

    target_uuid, target_title = matched[0]

    sch_files: list[Path] = []
    seen_sch: set[Path] = set()
    schematics = profile.get("schematics") or {}
    if isinstance(schematics, dict):
        for s_entry in schematics.values():
            if not isinstance(s_entry, dict):
                continue
            if _as_str(s_entry.get("board")) != target_uuid:
                continue
            sch_name = _as_str(s_entry.get("name"))
            if not sch_name:
                continue
            sch_subdir = project_root / "sch" / sch_name
            if sch_subdir.is_dir():
                for sf in sorted(sch_subdir.rglob("*.esch2")):
                    if sf not in seen_sch:
                        seen_sch.add(sf)
                        sch_files.append(sf)

    pcb_files: list[Path] = []
    seen_pcb: set[Path] = set()
    pcb_dir = project_root / "pcb"
    pcbs = profile.get("pcbs") or {}
    target_pcb_uuids: set[str] = set()
    if isinstance(pcbs, dict) and pcb_dir.exists():
        for p_key, p_entry in pcbs.items():
            if not isinstance(p_entry, dict):
                continue
            if _as_str(p_entry.get("board")) != target_uuid:
                continue
            puuid = _as_str(p_entry.get("uuid")) or _as_str(p_key)
            if puuid:
                target_pcb_uuids.add(puuid)
            pcb_title = _as_str(p_entry.get("title"))
            if pcb_title:
                candidate = pcb_dir / f"{pcb_title}.epcb2"
                if candidate.is_file() and candidate not in seen_pcb:
                    seen_pcb.add(candidate)
                    pcb_files.append(candidate)

        if not pcb_files and target_pcb_uuids:
            for pf in sorted(pcb_dir.rglob("*.epcb2")):
                if pf in seen_pcb:
                    continue
                for blk in parse_record_stream(pf):
                    if blk.doc_type == "PCB" and (
                        blk.uuid in target_pcb_uuids
                        or _as_str(blk.meta.get("board")) == target_uuid
                    ):
                        seen_pcb.add(pf)
                        pcb_files.append(pf)
                        break

    return target_title, sch_files, pcb_files


def parse_eprj3(
    project_path: str | Path,
    *,
    board_name: str | None = None,
    require_pcb: bool = False,
) -> ParsedBoard:
    """Deterministically parse a JLCEDA / EasyEDA Pro `.eprj3` folder project."""
    project_root, manifest_path = _resolve_project_paths(project_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if board_name is not None and board_name.strip():
        resolved_name, sch_files, pcb_files = _resolve_board_files(
            project_root, manifest, board_name
        )
    else:
        resolved_name = str(manifest.get("name") or project_root.name)
        sch_dir = project_root / "sch"
        pcb_dir = project_root / "pcb"
        sch_files = sorted(sch_dir.rglob("*.esch2")) if sch_dir.exists() else []
        pcb_files = sorted(pcb_dir.rglob("*.epcb2")) if pcb_dir.exists() else []

    components: dict[str, ComponentRecord] = {}
    _parse_schematics(sch_files, components)
    pad_net_count = _parse_pcbs(pcb_files, components)
    nets = _build_net_index(components)

    board = ParsedBoard(
        name=resolved_name,
        project_root=project_root,
        manifest_path=manifest_path,
        schematic_files=sch_files,
        pcb_files=pcb_files,
        components=components,
        nets=nets,
        pad_net_count=pad_net_count,
    )
    if require_pcb:
        board.validate_pcb_netlist()
    return board
