"""Mating specification and result models for BoardLink geometry engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from boardlink.models import (
    FpcCableType,
    FpcContactSide,
    MatingMode,
    MatingSpec,
    PadGeometry,
    PinPair,
)


@dataclass(frozen=True)
class UnmatchedPad:
    """Signal pad that could not be matched within tolerance or has no peer."""

    board_side: str
    refdes: str
    pin_number: str
    net_name: str
    x_mm: float
    y_mm: float
    nearest_peer_pin: str | None = None
    nearest_distance_mm: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "board_side": self.board_side,
            "refdes": self.refdes,
            "pin_number": self.pin_number,
            "net_name": self.net_name,
            "x_mm": round(self.x_mm, 4),
            "y_mm": round(self.y_mm, 4),
            "nearest_peer_pin": self.nearest_peer_pin,
            "nearest_distance_mm": (
                round(self.nearest_distance_mm, 4)
                if self.nearest_distance_mm is not None
                else None
            ),
        }


@dataclass
class MatingResult:
    """Complete deterministic mating output between Board A and Board B connectors."""

    spec: MatingSpec
    board_a_name: str
    board_b_name: str
    signal_pads_a: list[PadGeometry] = field(default_factory=list)
    signal_pads_b: list[PadGeometry] = field(default_factory=list)
    filtered_pads_a: list[PadGeometry] = field(default_factory=list)
    filtered_pads_b: list[PadGeometry] = field(default_factory=list)
    pitch_a_mm: float | None = None
    pitch_b_mm: float | None = None
    pin_pairs: list[PinPair] = field(default_factory=list)
    unmatched_a: list[UnmatchedPad] = field(default_factory=list)
    unmatched_b: list[UnmatchedPad] = field(default_factory=list)
    fpc_reversed: bool | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def max_displacement_mm(self) -> float:
        if not self.pin_pairs:
            return 0.0
        return max(p.displacement_mm for p in self.pin_pairs)

    def to_dict(self, include_context: bool = False) -> dict[str, Any]:
        return {
            "connection_id": self.spec.connection_id,
            "mode": self.spec.mode.value,
            "board_a": {
                "name": self.board_a_name,
                "refdes": self.spec.board_a_ref,
                "signal_pin_count": len(self.signal_pads_a),
                "filtered_pad_count": len(self.filtered_pads_a),
                "pitch_mm": round(self.pitch_a_mm, 4) if self.pitch_a_mm is not None else None,
            },
            "board_b": {
                "name": self.board_b_name,
                "refdes": self.spec.board_b_ref,
                "signal_pin_count": len(self.signal_pads_b),
                "filtered_pad_count": len(self.filtered_pads_b),
                "pitch_mm": round(self.pitch_b_mm, 4) if self.pitch_b_mm is not None else None,
            },
            "spec": self.spec.to_dict(),
            "fpc_reversed": self.fpc_reversed,
            "max_displacement_mm": round(self.max_displacement_mm, 4),
            "pin_pairs": [p.to_dict(include_context=include_context) for p in self.pin_pairs],
            "unmatched_a": [u.to_dict() for u in self.unmatched_a],
            "unmatched_b": [u.to_dict() for u in self.unmatched_b],
            "warnings": list(self.warnings),
        }


__all__ = [
    "FpcCableType",
    "FpcContactSide",
    "MatingMode",
    "MatingResult",
    "MatingSpec",
    "UnmatchedPad",
]
