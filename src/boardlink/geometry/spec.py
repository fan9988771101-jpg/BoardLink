"""Mating specification and result models for BoardLink geometry engine."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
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


@dataclass(frozen=True)
class MatingEntry:
    """Single resolved mating entry pairing two board paths (and optional sub-board names) with a `MatingSpec`."""

    board_a: Path
    board_b: Path
    spec: MatingSpec
    board_a_name: str | None = None
    board_b_name: str | None = None


@dataclass(frozen=True)
class MatingConfig:
    """Loaded `mating.json` or auto-discovered mating configuration."""

    source_path: Path
    case_name: str
    is_multi: bool
    entries: list[MatingEntry]
    discovered: bool = False
    ambiguities: tuple[dict[str, Any], ...] = ()
    discovery_notes: tuple[dict[str, Any], ...] = ()


def _resolve_board_path(
    *,
    override_path: str | None,
    entry_value: Any,
    top_value: Any,
    entry_project: Any,
    top_project: Any,
    base_dir: Path,
    field_name: str,
) -> Path:
    if override_path:
        return Path(override_path).resolve()
    raw_val = next(
        (v for v in (entry_value, top_value, entry_project, top_project) if v not in (None, "")),
        None,
    )
    if raw_val in (None, ""):
        raise ValueError(f"mating 配置缺少 {field_name} 工程路径。")
    path = Path(str(raw_val))
    return path.resolve() if path.is_absolute() else (base_dir / path).resolve()


def _resolve_board_name(
    *,
    override_name: str | None,
    entry_value: Any,
    top_value: Any,
) -> str | None:
    if override_name is not None and override_name.strip():
        return override_name.strip()
    raw_val = entry_value if entry_value not in (None, "") else top_value
    if raw_val in (None, ""):
        return None
    text = str(raw_val).strip()
    return text or None


def load_mating_config(
    config_path: str | Path,
    *,
    board_a_override: str | None = None,
    board_b_override: str | None = None,
    board_a_name_override: str | None = None,
    board_b_name_override: str | None = None,
    pitch_tolerance_override: float | None = None,
    pad_tolerance_override: float | None = None,
) -> MatingConfig:
    """Load single- or multi-connection `mating.json` into resolved `MatingConfig`."""
    cfg_path = Path(config_path).resolve()
    if not cfg_path.exists():
        raise FileNotFoundError(f"未找到 mating 配置文件: {cfg_path}")

    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    base_dir = cfg_path.parent

    if isinstance(raw, list):
        is_multi = True
        raw_items: list[Any] = raw
        top_board_a = None
        top_board_b = None
        top_project = None
        top_board_a_name = None
        top_board_b_name = None
        case_name = base_dir.name or cfg_path.stem
    elif isinstance(raw, dict):
        if "connections" in raw:
            is_multi = True
            conns = raw.get("connections")
            if not isinstance(conns, list) or not conns:
                raise ValueError("mating 配置中的 connections 必须是非空数组。")
            raw_items = conns
            top_board_a = raw.get("board_a")
            top_board_b = raw.get("board_b")
            top_project = raw.get("project")
            top_board_a_name = raw.get("board_a_name")
            top_board_b_name = raw.get("board_b_name")
            case_name = str(raw.get("case_name") or base_dir.name or cfg_path.stem)
        else:
            is_multi = False
            raw_items = [raw]
            top_board_a = raw.get("board_a")
            top_board_b = raw.get("board_b")
            top_project = raw.get("project")
            top_board_a_name = raw.get("board_a_name")
            top_board_b_name = raw.get("board_b_name")
            case_name = str(raw.get("case_name") or raw.get("connection_id") or cfg_path.stem)
    else:
        raise ValueError("mating 配置文件顶层必须是 JSON 对象或连接数组。")  # noqa: TRY004

    if not raw_items:
        raise ValueError("mating 配置文件至少需要包含一条连接定义。")

    entries: list[MatingEntry] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("connections 数组中的每条连接定义必须是 JSON 对象。")  # noqa: TRY004
        board_a_name = _resolve_board_name(
            override_name=board_a_name_override,
            entry_value=item.get("board_a_name"),
            top_value=top_board_a_name,
        )
        board_b_name = _resolve_board_name(
            override_name=board_b_name_override,
            entry_value=item.get("board_b_name"),
            top_value=top_board_b_name,
        )

        spec_dict = dict(item)
        if board_a_name is not None:
            spec_dict["board_a_name"] = board_a_name
        if board_b_name is not None:
            spec_dict["board_b_name"] = board_b_name
        if pitch_tolerance_override is not None:
            spec_dict["pitch_tolerance_mm"] = pitch_tolerance_override
        if pad_tolerance_override is not None:
            spec_dict["pad_tolerance_mm"] = pad_tolerance_override

        spec = MatingSpec.from_dict(spec_dict)
        board_a = _resolve_board_path(
            override_path=board_a_override,
            entry_value=item.get("board_a"),
            top_value=top_board_a,
            entry_project=item.get("project"),
            top_project=top_project,
            base_dir=base_dir,
            field_name="board_a",
        )
        board_b = _resolve_board_path(
            override_path=board_b_override,
            entry_value=item.get("board_b"),
            top_value=top_board_b,
            entry_project=item.get("project"),
            top_project=top_project,
            base_dir=base_dir,
            field_name="board_b",
        )
        entries.append(
            MatingEntry(
                board_a=board_a,
                board_b=board_b,
                spec=spec,
                board_a_name=board_a_name,
                board_b_name=board_b_name,
            )
        )

    return MatingConfig(
        source_path=cfg_path,
        case_name=case_name,
        is_multi=is_multi,
        entries=entries,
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
    "load_mating_config",
]
