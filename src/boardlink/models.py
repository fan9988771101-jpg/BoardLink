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


@dataclass
class ConnectorSpec:
    """Extracted connector specification from a single .eprj3 project."""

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
