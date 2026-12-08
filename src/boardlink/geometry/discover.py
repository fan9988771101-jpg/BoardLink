"""Deterministic connector auto-discovery and pairing for single-project multi-board `.eprj3`."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from boardlink.geometry.mating import _pin_natural_key
from boardlink.geometry.preprocess import (
    estimate_signal_pitch_mm,
    partition_signal_pads,
)
from boardlink.geometry.spec import (
    FpcCableType,
    FpcContactSide,
    MatingConfig,
    MatingEntry,
    MatingMode,
    MatingSpec,
)
from boardlink.models import LayerSide, PadGeometry
from boardlink.parser.eprj3 import (
    ComponentRecord,
    ParsedBoard,
    _resolve_project_paths,
    list_eprj3_boards,
    parse_eprj3,
)

_DUAL_ROW_FOOTPRINT_RE = re.compile(
    r"(?:^|[^0-9])2\s*[xX×]\s*\d+|\bR2-C\d+|\bC2-R\d+|双排",
    re.IGNORECASE,
)
_HEADER_FOOTPRINT_RE = re.compile(
    r"(?:^|[^a-z])(hdr|header|pinheader|conn|pz|ph|xh|gh|sh|zh|jst)(?:[^a-z]|$)|排针|排母|端子",
    re.IGNORECASE,
)
_FPC_KW_RE = re.compile(r"\bfpc\b|\bffc\b", re.IGNORECASE)


@dataclass(frozen=True)
class ConnectorProfile:
    """Normalized physical and geometric signature of one PCB-placed connector."""

    board_name: str
    refdes: str
    device_name: str
    footprint: str
    layer: LayerSide
    rotation_deg: float
    kind: str  # "fpc" | "header_dual" | "header_single" | "other"
    signal_pads: tuple[PadGeometry, ...]
    filtered_pads: tuple[PadGeometry, ...]
    pitch_mm: float | None

    @property
    def signal_pin_count(self) -> int:
        return len(self.signal_pads)


def _principal_axis_vector(pads: Sequence[PadGeometry]) -> tuple[float, float]:
    """Return unit vector along the connector's longitudinal axis oriented from min-pin to max-pin."""
    if len(pads) <= 1:
        return (1.0, 0.0)

    ordered_by_pin = sorted(pads, key=lambda p: _pin_natural_key(p.pin_number))
    p_low = ordered_by_pin[0]
    p_high = ordered_by_pin[-1]

    cx = sum(p.x_mm for p in pads) / len(pads)
    cy = sum(p.y_mm for p in pads) / len(pads)
    sxx = sum((p.x_mm - cx) ** 2 for p in pads)
    syy = sum((p.y_mm - cy) ** 2 for p in pads)
    sxy = sum((p.x_mm - cx) * (p.y_mm - cy) for p in pads)

    if abs(sxx - syy) < 1e-6 and abs(sxy) < 1e-6:
        # Symmetric (e.g. square 2x2): derive direction from lower-half vs upper-half centroids
        mid = max(1, len(ordered_by_pin) // 2)
        low_half = ordered_by_pin[:mid]
        high_half = ordered_by_pin[mid:]
        lx = sum(p.x_mm for p in low_half) / len(low_half)
        ly = sum(p.y_mm for p in low_half) / len(low_half)
        hx = sum(p.x_mm for p in high_half) / len(high_half)
        hy = sum(p.y_mm for p in high_half) / len(high_half)
        dx, dy = hx - lx, hy - ly
        norm = math.hypot(dx, dy)
        if norm > 1e-6:
            return (dx / norm, dy / norm)
        dx, dy = p_high.x_mm - p_low.x_mm, p_high.y_mm - p_low.y_mm
        norm = math.hypot(dx, dy)
        return (dx / norm, dy / norm) if norm > 1e-6 else (1.0, 0.0)

    theta = 0.5 * math.atan2(2.0 * sxy, sxx - syy)
    ux = math.cos(theta)
    uy = math.sin(theta)

    dx = p_high.x_mm - p_low.x_mm
    dy = p_high.y_mm - p_low.y_mm
    if dx * ux + dy * uy < 0:
        ux, uy = -ux, -uy
    return (ux, uy)


def _has_two_pad_rows(pads: Sequence[PadGeometry], pitch_mm: float | None) -> bool:
    """Detect whether signal pads form two distinct rows perpendicular to the principal axis."""
    if len(pads) < 4 or pitch_mm is None or pitch_mm <= 0:
        return False

    ux, uy = _principal_axis_vector(pads)
    vx, vy = -uy, ux  # perpendicular unit vector
    cx = sum(p.x_mm for p in pads) / len(pads)
    cy = sum(p.y_mm for p in pads) / len(pads)
    perp_coords = sorted((p.x_mm - cx) * vx + (p.y_mm - cy) * vy for p in pads)

    spread = perp_coords[-1] - perp_coords[0]
    if spread <= 0.4 * pitch_mm:
        return False

    clusters: list[list[float]] = []
    cluster_tol = max(0.25 * pitch_mm, 0.2)
    for val in perp_coords:
        if clusters and abs(val - clusters[-1][0]) <= cluster_tol:
            clusters[-1].append(val)
        else:
            clusters.append([val])
    return len(clusters) == 2 and all(len(c) >= 2 for c in clusters)


def classify_connector(
    comp: ComponentRecord,
    signal_pads: Sequence[PadGeometry],
    pitch_mm: float | None,
) -> str:
    """Classify connector into `fpc`, `header_dual`, `header_single`, or `other`."""
    haystack = " ".join([comp.refdes, comp.device_name, comp.footprint, *comp.tags])
    if _FPC_KW_RE.search(haystack) or "fpc" in haystack.lower() or "ffc" in haystack.lower():
        return "fpc"

    if _DUAL_ROW_FOOTPRINT_RE.search(haystack) or _has_two_pad_rows(signal_pads, pitch_mm):
        return "header_dual"

    # Single-row pad layout (negligible perpendicular spread) or explicit header/connector pattern
    if len(signal_pads) >= 2 and pitch_mm and pitch_mm > 0:
        ux, uy = _principal_axis_vector(signal_pads)
        vx, vy = -uy, ux
        cx = sum(p.x_mm for p in signal_pads) / len(signal_pads)
        cy = sum(p.y_mm for p in signal_pads) / len(signal_pads)
        perp = [(p.x_mm - cx) * vx + (p.y_mm - cy) * vy for p in signal_pads]
        if (max(perp) - min(perp)) <= 0.4 * pitch_mm:
            return "header_single"

    if _HEADER_FOOTPRINT_RE.search(haystack):
        return "header_single"
    return "other"


def _build_connector_profile(board_name: str, comp: ComponentRecord) -> ConnectorProfile | None:
    if not comp.has_pcb or comp.layer is None or comp.rotation_deg is None:
        return None
    signal_pads, filtered_pads = partition_signal_pads(comp.pads)
    if len(signal_pads) < 2:
        return None
    pitch_mm = estimate_signal_pitch_mm(signal_pads) or comp.pitch_mm
    kind = classify_connector(comp, signal_pads, pitch_mm)
    return ConnectorProfile(
        board_name=board_name,
        refdes=comp.refdes,
        device_name=comp.device_name,
        footprint=comp.footprint,
        layer=comp.layer,
        rotation_deg=comp.rotation_deg,
        kind=kind,
        signal_pads=tuple(signal_pads),
        filtered_pads=tuple(filtered_pads),
        pitch_mm=pitch_mm,
    )


def infer_b2b_rotation_offset_deg(
    profile_a: ConnectorProfile,
    profile_b: ConnectorProfile,
    *,
    mode: MatingMode,
    flip_axis: str = "y",
) -> float:
    """Infer planar `rotation_offset_deg` aligning Board A's signal pad axis to Board B's."""
    ua_x, ua_y = _principal_axis_vector(profile_a.signal_pads)
    ub_x, ub_y = _principal_axis_vector(profile_b.signal_pads)

    needs_flip = mode == MatingMode.B2B_FACE_TO_FACE and profile_a.layer == profile_b.layer
    if needs_flip:
        if flip_axis.strip().lower() == "x":
            ua_y = -ua_y
        else:
            ua_x = -ua_x

    angle_a = math.degrees(math.atan2(ua_y, ua_x))
    angle_b = math.degrees(math.atan2(ub_y, ub_x))
    delta = (angle_b - angle_a) % 360.0

    for cardinal in (0.0, 90.0, 180.0, 270.0, 360.0):
        if abs(delta - cardinal) <= 1.0:
            return 0.0 if cardinal == 360.0 else cardinal
    return round(delta, 2)


def _norm_spec_text(text: str) -> str:
    return re.sub(r"[\s_-]+", "", text.strip().lower())


def _pitch_matches(
    pitch_a: float | None,
    pitch_b: float | None,
    pitch_tolerance_mm: float,
) -> bool:
    if pitch_a is None or pitch_b is None:
        return False
    return abs(pitch_a - pitch_b) <= pitch_tolerance_mm


def _infer_pair_spec(
    conn_id: str,
    ca: ConnectorProfile,
    cb: ConnectorProfile,
    *,
    pitch_tolerance_mm: float,
    pad_tolerance_mm: float,
) -> tuple[MatingSpec, dict[str, Any]]:
    if ca.kind == "fpc":
        spec = MatingSpec(
            connection_id=conn_id,
            board_a_ref=ca.refdes,
            board_b_ref=cb.refdes,
            mode=MatingMode.FPC,
            contact_a=FpcContactSide.TOP_CONTACT,
            contact_b=FpcContactSide.TOP_CONTACT,
            cable_type=FpcCableType.SAME_SIDE,
            pitch_tolerance_mm=pitch_tolerance_mm,
            pad_tolerance_mm=pad_tolerance_mm,
            board_a_name=ca.board_name,
            board_b_name=cb.board_name,
        )
        reason = (
            f"同款 {ca.signal_pin_count}P ({ca.pitch_mm:.2f}mm) FPC 座配对，"
            "默认按 top_contact + same_side 推断。"
        )
    elif ca.layer != cb.layer:
        mode = MatingMode.B2B_FACE_TO_FACE
        flip_axis = "y"
        rot_offset = infer_b2b_rotation_offset_deg(ca, cb, mode=mode, flip_axis=flip_axis)
        spec = MatingSpec(
            connection_id=conn_id,
            board_a_ref=ca.refdes,
            board_b_ref=cb.refdes,
            mode=mode,
            rotation_offset_deg=rot_offset,
            flip_axis=flip_axis,
            pitch_tolerance_mm=pitch_tolerance_mm,
            pad_tolerance_mm=pad_tolerance_mm,
            board_a_name=ca.board_name,
            board_b_name=cb.board_name,
        )
        reason = (
            f"异层对接（{ca.layer.value} <-> {cb.layer.value}），"
            f"引脚数一致（{ca.signal_pin_count}P）且 Pitch 匹配（{ca.pitch_mm:.2f}mm），"
            f"推断为 b2b_face_to_face（rotation_offset_deg={rot_offset}）。"
        )
    else:
        mode = MatingMode.B2B_SAME_ORIENTATION
        rot_offset = infer_b2b_rotation_offset_deg(ca, cb, mode=mode)
        spec = MatingSpec(
            connection_id=conn_id,
            board_a_ref=ca.refdes,
            board_b_ref=cb.refdes,
            mode=mode,
            rotation_offset_deg=rot_offset,
            pitch_tolerance_mm=pitch_tolerance_mm,
            pad_tolerance_mm=pad_tolerance_mm,
            board_a_name=ca.board_name,
            board_b_name=cb.board_name,
        )
        reason = (
            f"同层对接（{ca.layer.value} <-> {cb.layer.value}），"
            f"引脚数一致（{ca.signal_pin_count}P）且 Pitch 匹配（{ca.pitch_mm:.2f}mm），"
            f"推断为 b2b_same_orientation（rotation_offset_deg={rot_offset}）。"
        )

    note = {
        "connection_id": conn_id,
        "board_a_name": ca.board_name,
        "board_a_ref": ca.refdes,
        "board_a_layer": ca.layer.value,
        "board_b_name": cb.board_name,
        "board_b_ref": cb.refdes,
        "board_b_layer": cb.layer.value,
        "connector_kind": ca.kind,
        "signal_pin_count": ca.signal_pin_count,
        "pitch_mm": round(ca.pitch_mm or 0.0, 4),
        "inferred_mode": spec.mode.value,
        "rotation_offset_deg": spec.rotation_offset_deg,
        "flip_axis": spec.flip_axis if spec.mode == MatingMode.B2B_FACE_TO_FACE else None,
        "contact_a": spec.contact_a.value if spec.contact_a else None,
        "contact_b": spec.contact_b.value if spec.contact_b else None,
        "cable_type": spec.cable_type.value if spec.cable_type else None,
        "reason": reason,
    }
    return spec, note


def _candidate_dict(c: ConnectorProfile) -> dict[str, Any]:
    return {
        "refdes": c.refdes,
        "device_name": c.device_name,
        "footprint": c.footprint,
        "layer": c.layer.value,
        "signal_pin_count": c.signal_pin_count,
        "pitch_mm": round(c.pitch_mm, 4) if c.pitch_mm is not None else None,
    }


def _resolve_bucket_pairs(
    a_list: list[ConnectorProfile],
    b_list: list[ConnectorProfile],
    *,
    board_a_name: str,
    board_b_name: str,
    kind: str,
    pin_count: int,
    pitch_mm: float,
) -> tuple[list[tuple[ConnectorProfile, ConnectorProfile]], list[dict[str, Any]]]:
    if len(a_list) == 1 and len(b_list) == 1:
        return [(a_list[0], b_list[0])], []

    # Try sub-bucketing by exact normalized footprint when multiple connectors share pin_count/pitch
    by_fp_a: dict[str, list[ConnectorProfile]] = {}
    by_fp_b: dict[str, list[ConnectorProfile]] = {}
    for c in a_list:
        by_fp_a.setdefault(_norm_spec_text(c.footprint) or _norm_spec_text(c.device_name), []).append(c)
    for c in b_list:
        by_fp_b.setdefault(_norm_spec_text(c.footprint) or _norm_spec_text(c.device_name), []).append(c)

    if set(by_fp_a.keys()) == set(by_fp_b.keys()) and all(
        len(by_fp_a[k]) == 1 and len(by_fp_b[k]) == 1 for k in by_fp_a
    ):
        pairs = [(by_fp_a[k][0], by_fp_b[k][0]) for k in sorted(by_fp_a)]
        return pairs, []

    ambiguity = {
        "board_a_name": board_a_name,
        "board_b_name": board_b_name,
        "connector_kind": kind,
        "signal_pin_count": pin_count,
        "pitch_mm": round(pitch_mm, 4),
        "candidates_a": [_candidate_dict(c) for c in a_list],
        "candidates_b": [_candidate_dict(c) for c in b_list],
        "reason": (
            f"子板 {board_a_name} ({[c.refdes for c in a_list]}) 与 "
            f"{board_b_name} ({[c.refdes for c in b_list]}) 存在多组同规格接插件候选"
            f"（{kind}, {pin_count}P, {pitch_mm:.2f}mm）。"
        ),
        "action": "请询问用户确认对接关系，或通过 --mating 显式指定 mating.json 覆盖。",
    }
    return [], [ambiguity]


def discover_mating_config(
    project_path: str | Path,
    *,
    pitch_tolerance_mm: float = 0.03,
    pad_tolerance_mm: float = 0.15,
) -> MatingConfig:
    """Auto-discover connector pairings across sub-boards inside one `.eprj3` project."""
    project_root, manifest_path = _resolve_project_paths(project_path)
    board_names = list_eprj3_boards(project_root)
    if len(board_names) < 2:
        raise ValueError(
            f"工程 '{manifest_path.stem}' 仅包含 {len(board_names)} 个子板（{board_names or '无'}），"
            "自动配对需要至少 2 个子板；若为双独立工程请使用 --mating 或 --board-a/--board-b。"
        )

    boards: list[ParsedBoard] = []
    profiles_by_board: dict[str, list[ConnectorProfile]] = {}
    for bname in board_names:
        parsed = parse_eprj3(project_root, board_name=bname, require_pcb=True)
        parsed.validate_pcb_netlist()
        boards.append(parsed)
        profiles: list[ConnectorProfile] = []
        for comp in parsed.connectors():
            prof = _build_connector_profile(parsed.name, comp)
            if prof is not None:
                profiles.append(prof)
        profiles_by_board[parsed.name] = profiles

    resolved_pairs: list[tuple[ConnectorProfile, ConnectorProfile]] = []
    ambiguities: list[dict[str, Any]] = []

    for i in range(len(boards)):
        for j in range(i + 1, len(boards)):
            ba_name = boards[i].name
            bb_name = boards[j].name
            profs_a = profiles_by_board[ba_name]
            profs_b = profiles_by_board[bb_name]

            # Build compatibility clusters across (kind, signal_pin_count, pitch_mm)
            buckets: list[
                tuple[str, int, float, list[ConnectorProfile], list[ConnectorProfile]]
            ] = []
            for ca in profs_a:
                if ca.pitch_mm is None:
                    continue
                compatible_b = [
                    cb
                    for cb in profs_b
                    if cb.kind == ca.kind
                    and cb.signal_pin_count == ca.signal_pin_count
                    and _pitch_matches(ca.pitch_mm, cb.pitch_mm, pitch_tolerance_mm)
                    and (
                        ca.kind != "other"
                        or _norm_spec_text(ca.footprint or ca.device_name)
                        == _norm_spec_text(cb.footprint or cb.device_name)
                    )
                ]
                if not compatible_b:
                    continue

                placed = False
                for kind, pin_cnt, ref_pitch, grp_a, grp_b in buckets:
                    if (
                        kind == ca.kind
                        and pin_cnt == ca.signal_pin_count
                        and abs(ref_pitch - ca.pitch_mm) <= pitch_tolerance_mm
                    ):
                        if ca not in grp_a:
                            grp_a.append(ca)
                        for cb in compatible_b:
                            if cb not in grp_b:
                                grp_b.append(cb)
                        placed = True
                        break
                if not placed:
                    buckets.append(
                        (ca.kind, ca.signal_pin_count, ca.pitch_mm, [ca], list(compatible_b))
                    )

            for kind, pin_cnt, ref_pitch, grp_a, grp_b in buckets:
                pairs, bucket_ambs = _resolve_bucket_pairs(
                    grp_a,
                    grp_b,
                    board_a_name=ba_name,
                    board_b_name=bb_name,
                    kind=kind,
                    pin_count=pin_cnt,
                    pitch_mm=ref_pitch,
                )
                resolved_pairs.extend(pairs)
                ambiguities.extend(bucket_ambs)

    if not resolved_pairs and not ambiguities:
        raise ValueError(
            f"未在工程 '{manifest_path.stem}' 的子板 {board_names} 之间发现可自动配对的接插件"
            "（需满足引脚数一致、Pitch 匹配且封装/类型兼容），请通过 --mating 显式指定。"
        )

    used_conn_ids: set[str] = set()
    entries: list[MatingEntry] = []
    notes: list[dict[str, Any]] = []
    for ca, cb in resolved_pairs:
        base_id = f"conn_{ca.refdes}_{cb.refdes}"
        conn_id = (
            base_id
            if base_id not in used_conn_ids
            else f"conn_{ca.board_name}_{ca.refdes}_{cb.board_name}_{cb.refdes}"
        )
        used_conn_ids.add(conn_id)
        spec, note = _infer_pair_spec(
            conn_id,
            ca,
            cb,
            pitch_tolerance_mm=pitch_tolerance_mm,
            pad_tolerance_mm=pad_tolerance_mm,
        )
        entries.append(
            MatingEntry(
                board_a=project_root,
                board_b=project_root,
                spec=spec,
                board_a_name=ca.board_name,
                board_b_name=cb.board_name,
            )
        )
        notes.append(note)

    return MatingConfig(
        source_path=manifest_path,
        case_name=manifest_path.stem,
        is_multi=True,
        entries=entries,
        discovered=True,
        ambiguities=tuple(ambiguities),
        discovery_notes=tuple(notes),
    )


__all__ = [
    "ConnectorProfile",
    "classify_connector",
    "discover_mating_config",
    "infer_b2b_rotation_offset_deg",
]
