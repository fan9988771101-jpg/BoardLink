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

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["category"] = self.category.value
        data["severity"] = self.severity.value
        data["verdict"] = self.verdict.value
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
            "pin_pairs": [asdict(p) for p in self.pin_pairs],
            "findings": [f.to_dict() for f in self.findings],
            "confirmed_count": self.confirmed_count,
            "metadata": self.metadata,
        }
