"""Core data contracts shared across parser, geometry, rules, reviewers, and CLI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class DefectCategory(str, Enum):
    SPATIAL_MIRROR = "spatial_mirror"
    POWER_CONFLICT = "power_conflict"
    SIGNAL_LEVEL_DIR = "signal_level_dir"
    BUS_FLOATING = "bus_floating"
    PHYSICAL_MISMATCH = "physical_mismatch"


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    INFO = "INFO"


class Verdict(str, Enum):
    DETERMINISTIC = "DETERMINISTIC"
    CONFIRMED = "CONFIRMED"
    REVIEW_NEEDED = "REVIEW_NEEDED"
    REJECTED = "REJECTED"


class LayerSide(str, Enum):
    TOP = "TOP"
    BOTTOM = "BOTTOM"


class MatingMode(str, Enum):
    B2B_FACE_TO_FACE = "b2b_face_to_face"
    B2B_SAME_ORIENTATION = "b2b_same_orientation"
    FPC = "fpc"


class FpcContactSide(str, Enum):
    TOP_CONTACT = "top_contact"
    BOTTOM_CONTACT = "bottom_contact"


class FpcCableType(str, Enum):
    SAME_SIDE = "same_side"
    OPPOSITE_SIDE = "opposite_side"


@dataclass(frozen=True)
class MatingSpec:
    """Declarative physical mating specification between Board A and Board B."""

    connection_id: str
    board_a_ref: str
    board_b_ref: str
    mode: MatingMode
    rotation_offset_deg: float = 0.0
    flip_axis: str = "y"
    anchor_pin_a: str | None = None
    anchor_pin_b: str | None = None
    contact_a: FpcContactSide | None = None
    contact_b: FpcContactSide | None = None
    cable_type: FpcCableType | None = None
    pitch_tolerance_mm: float = 0.03
    pad_tolerance_mm: float = 0.15
    board_a_name: str | None = None
    board_b_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "connection_id": self.connection_id,
            "board_a_ref": self.board_a_ref,
            "board_b_ref": self.board_b_ref,
            "mode": self.mode.value,
            "rotation_offset_deg": self.rotation_offset_deg,
            "flip_axis": self.flip_axis,
            "anchor_pin_a": self.anchor_pin_a,
            "anchor_pin_b": self.anchor_pin_b,
            "contact_a": self.contact_a.value if self.contact_a is not None else None,
            "contact_b": self.contact_b.value if self.contact_b is not None else None,
            "cable_type": self.cable_type.value if self.cable_type is not None else None,
            "pitch_tolerance_mm": self.pitch_tolerance_mm,
            "pad_tolerance_mm": self.pad_tolerance_mm,
            "board_a_name": self.board_a_name,
            "board_b_name": self.board_b_name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MatingSpec:
        """Construct a `MatingSpec` from a JSON-compatible dictionary."""
        if not isinstance(data, dict):
            raise ValueError("连接定义必须为 JSON 对象。")  # noqa: TRY004

        board_a_ref = str(data.get("board_a_ref") or "").strip()
        board_b_ref = str(data.get("board_b_ref") or "").strip()
        mode_raw = str(data.get("mode") or "").strip()
        if not board_a_ref or not board_b_ref or not mode_raw:
            raise ValueError("连接定义缺少必填字段: board_a_ref、board_b_ref 或 mode。")

        connection_id = str(data.get("connection_id") or f"{board_a_ref}_{board_b_ref}").strip()
        anchor_a = data.get("anchor_pin_a")
        anchor_b = data.get("anchor_pin_b")
        contact_a = data.get("contact_a")
        contact_b = data.get("contact_b")
        cable_type = data.get("cable_type")
        rot_raw = data.get("rotation_offset_deg")
        pitch_tol_raw = data.get("pitch_tolerance_mm")
        pad_tol_raw = data.get("pad_tolerance_mm")
        board_a_name = data.get("board_a_name")
        board_b_name = data.get("board_b_name")

        return cls(
            connection_id=connection_id,
            board_a_ref=board_a_ref,
            board_b_ref=board_b_ref,
            mode=MatingMode(mode_raw),
            rotation_offset_deg=float(rot_raw) if rot_raw is not None else 0.0,
            flip_axis=str(data.get("flip_axis") or "y"),
            anchor_pin_a=str(anchor_a).strip() if anchor_a not in (None, "") else None,
            anchor_pin_b=str(anchor_b).strip() if anchor_b not in (None, "") else None,
            contact_a=FpcContactSide(str(contact_a)) if contact_a not in (None, "") else None,
            contact_b=FpcContactSide(str(contact_b)) if contact_b not in (None, "") else None,
            cable_type=FpcCableType(str(cable_type)) if cable_type not in (None, "") else None,
            pitch_tolerance_mm=float(pitch_tol_raw) if pitch_tol_raw is not None else 0.03,
            pad_tolerance_mm=float(pad_tol_raw) if pad_tol_raw is not None else 0.15,
            board_a_name=str(board_a_name).strip() if board_a_name not in (None, "") else None,
            board_b_name=str(board_b_name).strip() if board_b_name not in (None, "") else None,
        )


@dataclass(frozen=True)
class PadGeometry:
    """Single pad physical coordinate in board-level millimeters."""

    pin_number: str
    x_mm: float
    y_mm: float
    layer: LayerSide
    net_name: str = ""
    pin_name: str = ""
    pad_id: str = ""
    local_x_mm: float | None = None
    local_y_mm: float | None = None
    pad_layer_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "pin_number": self.pin_number,
            "pad_id": self.pad_id,
            "x_mm": round(self.x_mm, 4),
            "y_mm": round(self.y_mm, 4),
            "layer": self.layer.value,
            "net_name": self.net_name,
            "pin_name": self.pin_name,
        }


@dataclass(frozen=True)
class Pin:
    """Logical + physical pin view of a connector or component."""

    pin_number: str
    pin_name: str = ""
    pin_type: str = "Undefined"
    net_name: str = ""
    x_mm: float | None = None
    y_mm: float | None = None
    layer: LayerSide | None = None
    pads: list[PadGeometry] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pin_number": self.pin_number,
            "pin_name": self.pin_name,
            "pin_type": self.pin_type,
            "net_name": self.net_name,
            "x_mm": round(self.x_mm, 4) if self.x_mm is not None else None,
            "y_mm": round(self.y_mm, 4) if self.y_mm is not None else None,
            "layer": self.layer.value if self.layer is not None else None,
            "pad_count": len(self.pads),
        }


@dataclass
class Connector:
    """Strongly typed connector model combining schematic and PCB geometry."""

    refdes: str
    device_name: str = ""
    footprint: str = ""
    layer: LayerSide | None = None
    x_mm: float | None = None
    y_mm: float | None = None
    rotation_deg: float | None = None
    pitch_mm: float | None = None
    pins: list[Pin] = field(default_factory=list)
    pads: list[PadGeometry] = field(default_factory=list)

    @property
    def pin_count(self) -> int:
        return len(self.pins) if self.pins else len(self.pads)

    def to_dict(self) -> dict[str, Any]:
        return {
            "designator": self.refdes,
            "device_name": self.device_name,
            "footprint": self.footprint,
            "layer": self.layer.value if self.layer is not None else None,
            "x_mm": round(self.x_mm, 4) if self.x_mm is not None else None,
            "y_mm": round(self.y_mm, 4) if self.y_mm is not None else None,
            "rotation_deg": self.rotation_deg,
            "pitch_mm": round(self.pitch_mm, 4) if self.pitch_mm is not None else None,
            "pin_count": self.pin_count,
            "pad_count": len(self.pads),
            "pins": [p.to_dict() for p in self.pins],
        }


@dataclass
class Board:
    """Strongly typed board summary for multi-board interconnection analysis."""

    name: str
    project_path: str
    schematic_files: list[str] = field(default_factory=list)
    pcb_files: list[str] = field(default_factory=list)
    component_count: int = 0
    net_count: int = 0
    connectors: list[Connector] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "board_name": self.name,
            "project_path": self.project_path,
            "schematic_files": self.schematic_files,
            "pcb_files": self.pcb_files,
            "component_count": self.component_count,
            "net_count": self.net_count,
            "connectors": [c.to_dict() for c in self.connectors],
        }


@dataclass
class ConnectorSpec:
    """Geometry-focused connector specification used by mating & rules layers."""

    board_name: str
    refdes: str
    footprint: str
    layer: LayerSide
    rotation_deg: float
    pitch_mm: float | None = None
    pads: list[PadGeometry] = field(default_factory=list)

    @property
    def pin_count(self) -> int:
        return len(self.pads)


@dataclass(frozen=True)
class PinPair:
    """Deterministic physical Pin-to-Pin contact between Board A and Board B."""

    connection_id: str
    board_a_ref: str
    board_a_pin: str
    board_a_net: str
    board_b_ref: str
    board_b_pin: str
    board_b_net: str
    displacement_mm: float = 0.0
    board_a_context: dict[str, Any] = field(default_factory=dict)
    board_b_context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, include_context: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "connection_id": self.connection_id,
            "board_a_ref": self.board_a_ref,
            "board_a_pin": self.board_a_pin,
            "board_a_net": self.board_a_net,
            "board_b_ref": self.board_b_ref,
            "board_b_pin": self.board_b_pin,
            "board_b_net": self.board_b_net,
            "displacement_mm": round(self.displacement_mm, 4),
        }
        if include_context:
            data["board_a_context"] = self.board_a_context
            data["board_b_context"] = self.board_b_context
        return data


@dataclass
class Finding:
    """Unified defect finding emitted by deterministic rules or LLM reviewers."""

    id: str
    category: DefectCategory
    severity: Severity
    connection_id: str
    title: str
    pin_pairs: list[str]
    evidence: str
    recommendation: str
    verdict: Verdict = Verdict.REVIEW_NEEDED
    sources: list[str] = field(default_factory=list)

    @property
    def allow_writeback(self) -> bool:
        return self.verdict in (Verdict.DETERMINISTIC, Verdict.CONFIRMED)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["category"] = self.category.value
        data["severity"] = self.severity.value
        data["verdict"] = self.verdict.value
        data["allow_writeback"] = self.allow_writeback
        return data


@dataclass
class AuditReport:
    """Final adjudicated multi-board interconnect audit report."""

    case_name: str
    board_a: str
    board_b: str
    pin_pairs: list[PinPair] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def confirmed_count(self) -> int:
        return sum(
            1
            for f in self.findings
            if f.verdict in (Verdict.CONFIRMED, Verdict.DETERMINISTIC)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_name": self.case_name,
            "board_a": self.board_a,
            "board_b": self.board_b,
            "pin_pairs": [p.to_dict(include_context=False) for p in self.pin_pairs],
            "findings": [f.to_dict() for f in self.findings],
            "confirmed_count": self.confirmed_count,
            "metadata": self.metadata,
        }
