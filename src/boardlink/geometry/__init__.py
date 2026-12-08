"""Deterministic 3D rigid-body and FPC mating engine for BoardLink."""

from boardlink.geometry.mating import mate_boards, mate_connectors
from boardlink.geometry.preprocess import (
    estimate_signal_pitch_mm,
    filter_signal_pads,
    is_shield_or_mechanical_label,
    partition_signal_pads,
)
from boardlink.geometry.spec import (
    FpcCableType,
    FpcContactSide,
    MatingConfig,
    MatingEntry,
    MatingMode,
    MatingResult,
    MatingSpec,
    UnmatchedPad,
    load_mating_config,
)

__all__ = [
    "FpcCableType",
    "FpcContactSide",
    "MatingConfig",
    "MatingEntry",
    "MatingMode",
    "MatingResult",
    "MatingSpec",
    "UnmatchedPad",
    "estimate_signal_pitch_mm",
    "filter_signal_pads",
    "is_shield_or_mechanical_label",
    "load_mating_config",
    "mate_boards",
    "mate_connectors",
    "partition_signal_pads",
]
