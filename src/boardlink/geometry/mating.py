"""Deterministic 3D rigid-body B2B and principal-axis FPC mating engine."""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from typing import Any

from boardlink.geometry.preprocess import (
    estimate_signal_pitch_mm,
    partition_signal_pads,
)
from boardlink.geometry.spec import (
    FpcCableType,
    MatingMode,
    MatingResult,
    MatingSpec,
    UnmatchedPad,
)
from boardlink.models import ConnectorSpec, LayerSide, PadGeometry, PinPair

_DUMMY_PENALTY = 1_000_000.0
_PIN_SPLIT_RE = re.compile(r"^([A-Za-z_]*?)(\d+)$")


def _pin_natural_key(pin_number: str) -> tuple[int, str, int, str]:
    text = pin_number.strip()
    if text.isdigit():
        return (0, "", int(text), text)
    m = _PIN_SPLIT_RE.match(text)
    if m:
        return (1, m.group(1).upper(), int(m.group(2)), text)
    return (2, text.upper(), 0, text)


def _hungarian_min_cost(cost: list[list[float]]) -> list[int]:
    """Solve square linear assignment via Kuhn-Munkres (1-indexed internal arrays)."""
    n = len(cost)
    if n == 0:
        return []

    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    assignment = [-1] * n
    for j in range(1, n + 1):
        if p[j] != 0:
            assignment[p[j] - 1] = j - 1
    return assignment


def _resolve_b2b_origins(
    pads_a: Sequence[PadGeometry],
    pads_b: Sequence[PadGeometry],
    spec: MatingSpec,
) -> tuple[tuple[float, float], tuple[float, float]]:
    if bool(spec.anchor_pin_a) != bool(spec.anchor_pin_b):
        raise ValueError(
            "anchor_pin_a 与 anchor_pin_b 必须同时指定或同时留空。"
        )
    if spec.anchor_pin_a and spec.anchor_pin_b:
        pad_a = next((p for p in pads_a if p.pin_number == spec.anchor_pin_a), None)
        pad_b = next((p for p in pads_b if p.pin_number == spec.anchor_pin_b), None)
        if pad_a is None:
            raise ValueError(
                f"锚点引脚 {spec.board_a_ref}.{spec.anchor_pin_a} 不在有效信号焊盘中。"
            )
        if pad_b is None:
            raise ValueError(
                f"锚点引脚 {spec.board_b_ref}.{spec.anchor_pin_b} 不在有效信号焊盘中。"
            )
        return (pad_a.x_mm, pad_a.y_mm), (pad_b.x_mm, pad_b.y_mm)

    origin_a = (
        sum(p.x_mm for p in pads_a) / len(pads_a),
        sum(p.y_mm for p in pads_a) / len(pads_a),
    )
    origin_b = (
        sum(p.x_mm for p in pads_b) / len(pads_b),
        sum(p.y_mm for p in pads_b) / len(pads_b),
    )
    return origin_a, origin_b


def _project_b2b_pads(
    pads_a: Sequence[PadGeometry],
    pads_b: Sequence[PadGeometry],
    spec: MatingSpec,
    layer_a: LayerSide | None = None,
    layer_b: LayerSide | None = None,
) -> list[tuple[float, float]]:
    """Project Board A signal pads into Board B's coordinate frame."""
    if not pads_a or not pads_b:
        return []

    (ox_a, oy_a), (ox_b, oy_b) = _resolve_b2b_origins(pads_a, pads_b, spec)
    flip_axis = spec.flip_axis.strip().lower()
    if flip_axis not in ("x", "y"):
        raise ValueError(f"Unsupported flip_axis {spec.flip_axis!r}; expected 'x' or 'y'.")

    eff_a = layer_a or pads_a[0].layer
    eff_b = layer_b or pads_b[0].layer
    # When both connectors are on the same side (e.g. TOP <-> TOP), Board A must flip upside down
    # to mate face-to-face; when on opposite sides (BOTTOM <-> TOP), they already face each other.
    needs_flip = spec.mode == MatingMode.B2B_FACE_TO_FACE and eff_a == eff_b

    rad = math.radians(spec.rotation_offset_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    projected: list[tuple[float, float]] = []
    for pad in pads_a:
        dx = pad.x_mm - ox_a
        dy = pad.y_mm - oy_a
        if needs_flip:
            if flip_axis == "y":
                fx, fy = -dx, dy
            else:
                fx, fy = dx, -dy
        else:
            fx, fy = dx, dy

        rx = fx * cos_a - fy * sin_a
        ry = fx * sin_a + fy * cos_a
        projected.append((ox_b + rx, oy_b + ry))
    return projected


def _nearest_peer_info(
    x: float,
    y: float,
    peers: Sequence[tuple[PadGeometry, tuple[float, float]]],
) -> tuple[str | None, float | None]:
    if not peers:
        return None, None
    best_pin: str | None = None
    best_dist = float("inf")
    for peer_pad, (px, py) in peers:
        d = math.hypot(x - px, y - py)
        if d < best_dist:
            best_dist = d
            best_pin = peer_pad.pin_number
    return best_pin, best_dist


def _build_pin_pair(
    spec: MatingSpec,
    pad_a: PadGeometry,
    pad_b: PadGeometry,
    displacement_mm: float,
    context_a_fn: Callable[[str], dict[str, Any]] | None,
    context_b_fn: Callable[[str], dict[str, Any]] | None,
) -> PinPair:
    return PinPair(
        connection_id=spec.connection_id,
        board_a_ref=spec.board_a_ref,
        board_a_pin=pad_a.pin_number,
        board_a_net=pad_a.net_name,
        board_b_ref=spec.board_b_ref,
        board_b_pin=pad_b.pin_number,
        board_b_net=pad_b.net_name,
        displacement_mm=round(displacement_mm, 4),
        board_a_context=context_a_fn(pad_a.pin_number) if context_a_fn else {},
        board_b_context=context_b_fn(pad_b.pin_number) if context_b_fn else {},
    )


def _mate_b2b(
    spec: MatingSpec,
    pads_a: list[PadGeometry],
    pads_b: list[PadGeometry],
    context_a_fn: Callable[[str], dict[str, Any]] | None,
    context_b_fn: Callable[[str], dict[str, Any]] | None,
    layer_a: LayerSide | None = None,
    layer_b: LayerSide | None = None,
) -> tuple[list[PinPair], list[UnmatchedPad], list[UnmatchedPad], list[str]]:
    if not pads_a or not pads_b:
        warnings = [
            f"{spec.connection_id}: 有效信号焊盘为空 (A={len(pads_a)}, B={len(pads_b)})，无法执行刚体匹配。"
        ]
        unmatched_a = [
            UnmatchedPad("A", spec.board_a_ref, p.pin_number, p.net_name, p.x_mm, p.y_mm)
            for p in pads_a
        ]
        unmatched_b = [
            UnmatchedPad("B", spec.board_b_ref, p.pin_number, p.net_name, p.x_mm, p.y_mm)
            for p in pads_b
        ]
        return [], unmatched_a, unmatched_b, warnings

    proj_a = _project_b2b_pads(pads_a, pads_b, spec, layer_a=layer_a, layer_b=layer_b)
    m = len(pads_a)
    n = len(pads_b)
    k = max(m, n)
    tol = spec.pad_tolerance_mm

    cost = [[_DUMMY_PENALTY] * k for _ in range(k)]
    raw_dist = [[0.0] * n for _ in range(m)]
    for i in range(m):
        ax, ay = proj_a[i]
        for j in range(n):
            d = math.hypot(ax - pads_b[j].x_mm, ay - pads_b[j].y_mm)
            raw_dist[i][j] = d
            cost[i][j] = d if d <= tol else (_DUMMY_PENALTY + d)

    assignment = _hungarian_min_cost(cost)
    matched_a_idx: set[int] = set()
    matched_b_idx: set[int] = set()
    pairs: list[PinPair] = []

    for i in range(m):
        j = assignment[i]
        if 0 <= j < n and raw_dist[i][j] <= tol:
            matched_a_idx.add(i)
            matched_b_idx.add(j)
            pairs.append(
                _build_pin_pair(
                    spec,
                    pads_a[i],
                    pads_b[j],
                    raw_dist[i][j],
                    context_a_fn,
                    context_b_fn,
                )
            )

    pairs.sort(key=lambda p: _pin_natural_key(p.board_a_pin))

    peers_b = [(p, (p.x_mm, p.y_mm)) for p in pads_b]
    peers_a = [(pads_a[i], proj_a[i]) for i in range(m)]

    unmatched_a: list[UnmatchedPad] = []
    for i, pad in enumerate(pads_a):
        if i in matched_a_idx:
            continue
        ax, ay = proj_a[i]
        nearest_pin, nearest_dist = _nearest_peer_info(ax, ay, peers_b)
        unmatched_a.append(
            UnmatchedPad(
                board_side="A",
                refdes=spec.board_a_ref,
                pin_number=pad.pin_number,
                net_name=pad.net_name,
                x_mm=ax,
                y_mm=ay,
                nearest_peer_pin=nearest_pin,
                nearest_distance_mm=nearest_dist,
            )
        )

    unmatched_b: list[UnmatchedPad] = []
    for j, pad in enumerate(pads_b):
        if j in matched_b_idx:
            continue
        nearest_pin, nearest_dist = _nearest_peer_info(pad.x_mm, pad.y_mm, peers_a)
        unmatched_b.append(
            UnmatchedPad(
                board_side="B",
                refdes=spec.board_b_ref,
                pin_number=pad.pin_number,
                net_name=pad.net_name,
                x_mm=pad.x_mm,
                y_mm=pad.y_mm,
                nearest_peer_pin=nearest_pin,
                nearest_distance_mm=nearest_dist,
            )
        )

    warnings: list[str] = []
    if unmatched_a or unmatched_b:
        warnings.append(
            f"{spec.connection_id}: 存在无法在 ±{tol:.2f} mm 内完成刚体对齐的未配对信号焊盘 "
            f"(Board A 未配对 {len(unmatched_a)} 个, Board B 未配对 {len(unmatched_b)} 个)。"
        )
    return pairs, unmatched_a, unmatched_b, warnings


def _sort_pads_along_principal_axis(
    pads: Sequence[PadGeometry],
    rotation_deg: float = 0.0,
) -> list[PadGeometry]:
    """Sort pads strictly by geometric projection along the connector's principal axis."""
    if len(pads) <= 1:
        return list(pads)

    cx = sum(p.x_mm for p in pads) / len(pads)
    cy = sum(p.y_mm for p in pads) / len(pads)
    sxx = sum((p.x_mm - cx) ** 2 for p in pads)
    syy = sum((p.y_mm - cy) ** 2 for p in pads)
    sxy = sum((p.x_mm - cx) * (p.y_mm - cy) for p in pads)

    theta = 0.5 * math.atan2(2.0 * sxy, sxx - syy)
    ux = math.cos(theta)
    uy = math.sin(theta)

    # Align eigenvector sign against PCB rotation direction as a deterministic initial orientation
    ref_x = math.cos(math.radians(rotation_deg))
    ref_y = math.sin(math.radians(rotation_deg))
    if ux * ref_x + uy * ref_y < 0:
        ux, uy = -ux, -uy

    ordered = sorted(
        pads,
        key=lambda p: (round((p.x_mm - cx) * ux + (p.y_mm - cy) * uy, 6), _pin_natural_key(p.pin_number)),
    )

    # Normalize direction so physical Pin-1 end precedes physical Pin-N end regardless of PCB rotation
    if _pin_natural_key(ordered[0].pin_number) > _pin_natural_key(ordered[-1].pin_number):
        ordered.reverse()

    return ordered


def _mate_fpc(
    spec: MatingSpec,
    pads_a: list[PadGeometry],
    pads_b: list[PadGeometry],
    rotation_a_deg: float,
    rotation_b_deg: float,
    context_a_fn: Callable[[str], dict[str, Any]] | None,
    context_b_fn: Callable[[str], dict[str, Any]] | None,
) -> tuple[list[PinPair], list[UnmatchedPad], list[UnmatchedPad], bool, list[str]]:
    if spec.contact_a is None or spec.contact_b is None or spec.cable_type is None:
        raise ValueError(
            "FPC 模式必须同时提供 contact_a、contact_b 和 cable_type 参数。"
        )

    ordered_a = _sort_pads_along_principal_axis(pads_a, rotation_a_deg)
    ordered_b = _sort_pads_along_principal_axis(pads_b, rotation_b_deg)

    # Same-side cable reverses when both ends have identical contact orientation;
    # Opposite-side cable reverses when the two ends have different contact orientations.
    should_reverse = (spec.contact_a == spec.contact_b) == (
        spec.cable_type == FpcCableType.SAME_SIDE
    )
    seq_b = list(reversed(ordered_b)) if should_reverse else ordered_b

    pair_count = min(len(ordered_a), len(seq_b))
    pairs = [
        _build_pin_pair(
            spec,
            ordered_a[i],
            seq_b[i],
            0.0,
            context_a_fn,
            context_b_fn,
        )
        for i in range(pair_count)
    ]

    unmatched_a = [
        UnmatchedPad("A", spec.board_a_ref, p.pin_number, p.net_name, p.x_mm, p.y_mm)
        for p in ordered_a[pair_count:]
    ]
    unmatched_b = [
        UnmatchedPad("B", spec.board_b_ref, p.pin_number, p.net_name, p.x_mm, p.y_mm)
        for p in seq_b[pair_count:]
    ]

    warnings: list[str] = []
    if unmatched_a or unmatched_b:
        warnings.append(
            f"{spec.connection_id}: FPC 有效信号引脚数不一致 "
            f"(A={len(ordered_a)}, B={len(ordered_b)})，存在未配对引脚。"
        )
    return pairs, unmatched_a, unmatched_b, should_reverse, warnings


def mate_connectors(
    conn_a: ConnectorSpec,
    conn_b: ConnectorSpec,
    spec: MatingSpec,
    context_a_fn: Callable[[str], dict[str, Any]] | None = None,
    context_b_fn: Callable[[str], dict[str, Any]] | None = None,
) -> MatingResult:
    """Compute deterministic Pin-to-Pin mapping between two `ConnectorSpec` objects."""
    signal_a, filtered_a = partition_signal_pads(conn_a.pads)
    signal_b, filtered_b = partition_signal_pads(conn_b.pads)

    pitch_a = estimate_signal_pitch_mm(signal_a) or conn_a.pitch_mm
    pitch_b = estimate_signal_pitch_mm(signal_b) or conn_b.pitch_mm

    if spec.mode in (MatingMode.B2B_FACE_TO_FACE, MatingMode.B2B_SAME_ORIENTATION):
        pairs, unmatched_a, unmatched_b, warnings = _mate_b2b(
            spec,
            signal_a,
            signal_b,
            context_a_fn,
            context_b_fn,
            layer_a=conn_a.layer,
            layer_b=conn_b.layer,
        )
        fpc_reversed = None
    elif spec.mode == MatingMode.FPC:
        pairs, unmatched_a, unmatched_b, fpc_reversed, warnings = _mate_fpc(
            spec,
            signal_a,
            signal_b,
            conn_a.rotation_deg,
            conn_b.rotation_deg,
            context_a_fn,
            context_b_fn,
        )
    else:
        raise ValueError(f"Unsupported mating mode: {spec.mode!r}")

    return MatingResult(
        spec=spec,
        board_a_name=conn_a.board_name,
        board_b_name=conn_b.board_name,
        signal_pads_a=signal_a,
        signal_pads_b=signal_b,
        filtered_pads_a=filtered_a,
        filtered_pads_b=filtered_b,
        pitch_a_mm=pitch_a,
        pitch_b_mm=pitch_b,
        pin_pairs=pairs,
        unmatched_a=unmatched_a,
        unmatched_b=unmatched_b,
        fpc_reversed=fpc_reversed,
        warnings=warnings,
    )


def mate_boards(
    board_a: Any,
    board_b: Any,
    spec: MatingSpec,
    *,
    include_context: bool = False,
) -> MatingResult:
    """Mate two `ParsedBoard` instances according to `MatingSpec`."""
    from boardlink.context import extract_pin_subcircuit_context

    board_a.validate_pcb_netlist()
    board_b.validate_pcb_netlist()

    conn_a = board_a.get_component(spec.board_a_ref).to_connector_spec(board_a.name)
    conn_b = board_b.get_component(spec.board_b_ref).to_connector_spec(board_b.name)

    ctx_a = (
        (
            lambda pin_num: extract_pin_subcircuit_context(
                board_a, spec.board_a_ref, pin_num, include_legacy_peers=True
            )
        )
        if include_context
        else None
    )
    ctx_b = (
        (
            lambda pin_num: extract_pin_subcircuit_context(
                board_b, spec.board_b_ref, pin_num, include_legacy_peers=True
            )
        )
        if include_context
        else None
    )
    return mate_connectors(conn_a, conn_b, spec, context_a_fn=ctx_a, context_b_fn=ctx_b)
