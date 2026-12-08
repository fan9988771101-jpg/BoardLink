"""Pad preprocessing: shield/mechanical-ear filtering and nominal pitch estimation."""

from __future__ import annotations

import math
import re
from collections import deque
from collections.abc import Sequence

from boardlink.models import PadGeometry

_SHIELD_LABEL_RE = re.compile(
    r"^(SH|SHIELD|MH|MP|MECH|MOUNT|SHELL|PEG|TAB|CASE|FRAME)\d*$|^(S|M)\d+$",
    re.IGNORECASE,
)


def is_shield_or_mechanical_label(pin_number: str) -> bool:
    """Return True if `pin_number` represents a shield or mechanical mounting pad."""
    text = pin_number.strip()
    if not text or text == "0":
        return True
    return bool(_SHIELD_LABEL_RE.match(text))


def _merge_same_pin_pads(pads: Sequence[PadGeometry]) -> list[PadGeometry]:
    """Collapse multiple physical pads sharing one pin_number to their centroid."""
    grouped: dict[str, list[PadGeometry]] = {}
    for pad in pads:
        grouped.setdefault(pad.pin_number.strip(), []).append(pad)

    merged: list[PadGeometry] = []
    for pin_num, group in grouped.items():
        if len(group) == 1:
            merged.append(group[0])
            continue
        cx = sum(p.x_mm for p in group) / len(group)
        cy = sum(p.y_mm for p in group) / len(group)
        net_name = next((p.net_name for p in group if p.net_name.strip()), "")
        pin_name = next((p.pin_name for p in group if p.pin_name.strip()), "")
        first = group[0]
        merged.append(
            PadGeometry(
                pin_number=pin_num,
                x_mm=cx,
                y_mm=cy,
                layer=first.layer,
                net_name=net_name,
                pin_name=pin_name,
                pad_id=first.pad_id,
                pad_layer_id=first.pad_layer_id,
            )
        )
    return merged


def estimate_signal_pitch_mm(pads: Sequence[PadGeometry]) -> float | None:
    """Estimate nominal pad pitch (mm) from signal pads' nearest-neighbor distances."""
    deduped = _merge_same_pin_pads(pads)
    if len(deduped) < 2:
        return None

    nearest_dists: list[float] = []
    for i, pad_i in enumerate(deduped):
        best = float("inf")
        for j, pad_j in enumerate(deduped):
            if i == j:
                continue
            d = math.hypot(pad_i.x_mm - pad_j.x_mm, pad_i.y_mm - pad_j.y_mm)
            if d > 1e-4 and d < best:
                best = d
        if best < float("inf"):
            nearest_dists.append(best)

    if not nearest_dists:
        return None
    nearest_dists.sort()
    return round(nearest_dists[len(nearest_dists) // 2], 4)


def _reachable_indices(
    pads: Sequence[PadGeometry], seed_indices: list[int], max_step_mm: float
) -> set[int]:
    visited = set(seed_indices)
    queue = deque(seed_indices)
    while queue:
        idx = queue.popleft()
        u = pads[idx]
        for nxt, v in enumerate(pads):
            if nxt in visited:
                continue
            if math.hypot(u.x_mm - v.x_mm, u.y_mm - v.y_mm) <= max_step_mm:
                visited.add(nxt)
                queue.append(nxt)
    return visited


def _largest_component_indices(pads: Sequence[PadGeometry], max_step_mm: float) -> set[int]:
    unvisited = set(range(len(pads)))
    best_comp: set[int] = set()
    while unvisited:
        seed = min(unvisited)
        comp = _reachable_indices(pads, [seed], max_step_mm)
        unvisited -= comp
        if len(comp) > len(best_comp):
            best_comp = comp
    return best_comp


def partition_signal_pads(
    pads: Sequence[PadGeometry],
) -> tuple[list[PadGeometry], list[PadGeometry]]:
    """Split connector pads into `(signal_pads, filtered_pads)`.

    Rules enforced:
    1. Filter shield/mechanical pin labels (`"0"`, `SH*`, `MH*`, `MP*`, etc.).
    2. Collapse duplicate pads that share the same signal `pin_number`.
    3. Filter off-array unnetted mechanical ears (`net_name == ""` disconnected from
       the main signal array), while preserving in-array unnetted NC signal pins.
    """
    filtered: list[PadGeometry] = []
    named_candidates: list[PadGeometry] = []
    for pad in pads:
        if is_shield_or_mechanical_label(pad.pin_number):
            filtered.append(pad)
        else:
            named_candidates.append(pad)

    remaining = _merge_same_pin_pads(named_candidates)
    if len(remaining) <= 2:
        return remaining, filtered

    connected_indices = [i for i, p in enumerate(remaining) if p.net_name.strip()]
    unnetted_indices = [i for i, p in enumerate(remaining) if not p.net_name.strip()]
    if not unnetted_indices:
        return remaining, filtered

    keep_indices: set[int] = set(range(len(remaining)))
    if len(connected_indices) >= 2:
        connected_pads = [remaining[i] for i in connected_indices]
        base_pitch = estimate_signal_pitch_mm(connected_pads)
        if base_pitch and base_pitch > 0:
            # Connected pins + any unnetted NC pin within 1.75x nominal pitch stay in array
            keep_indices = _reachable_indices(remaining, connected_indices, 1.75 * base_pitch)
    elif len(remaining) >= 4:
        base_pitch = estimate_signal_pitch_mm(remaining)
        if base_pitch and base_pitch > 0:
            main_comp = _largest_component_indices(remaining, 1.75 * base_pitch)
            if len(main_comp) >= 2:
                keep_indices = main_comp | set(connected_indices)

    signal_pads: list[PadGeometry] = []
    for idx, pad in enumerate(remaining):
        if idx not in keep_indices and not pad.net_name.strip():
            filtered.append(pad)
        else:
            signal_pads.append(pad)

    return signal_pads, filtered


def filter_signal_pads(pads: Sequence[PadGeometry]) -> list[PadGeometry]:
    """Return filtered signal pads (excluding shield shells and off-array mechanical ears)."""
    signal_pads, _ = partition_signal_pads(pads)
    return signal_pads
