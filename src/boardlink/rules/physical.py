"""Deterministic physical mating validation rules (`PHYSICAL_MISMATCH`)."""

from __future__ import annotations

from boardlink.geometry.spec import MatingMode, MatingResult
from boardlink.models import DefectCategory, Finding, Severity, Verdict

_SOURCE_TAG = "deterministic_rules.physical"


def _format_unmatched_list(mating: MatingResult) -> tuple[list[str], list[str]]:
    pin_refs: list[str] = []
    details: list[str] = []
    for u in mating.unmatched_a:
        ref = f"{u.refdes}.{u.pin_number}"
        pin_refs.append(ref)
        if u.nearest_peer_pin is not None and u.nearest_distance_mm is not None:
            details.append(
                f"{ref}({u.net_name or 'NC'})->最近对端 {mating.spec.board_b_ref}.{u.nearest_peer_pin} "
                f"距 {u.nearest_distance_mm:.4f}mm"
            )
        else:
            details.append(f"{ref}({u.net_name or 'NC'})")
    for u in mating.unmatched_b:
        ref = f"{u.refdes}.{u.pin_number}"
        pin_refs.append(ref)
        if u.nearest_peer_pin is not None and u.nearest_distance_mm is not None:
            details.append(
                f"{ref}({u.net_name or 'NC'})->最近对端 {mating.spec.board_a_ref}.{u.nearest_peer_pin} "
                f"距 {u.nearest_distance_mm:.4f}mm"
            )
        else:
            details.append(f"{ref}({u.net_name or 'NC'})")
    return pin_refs, details


def check_physical_mating(mating: MatingResult) -> list[Finding]:
    """Run deterministic physical防呆 checks on a `MatingResult`."""
    findings: list[Finding] = []
    spec = mating.spec
    conn_id = spec.connection_id
    count_a = len(mating.signal_pads_a)
    count_b = len(mating.signal_pads_b)

    # 1. Pin count consistency
    if count_a == 0 or count_b == 0 or count_a != count_b:
        findings.append(
            Finding(
                id=f"BL-PHYS-PINCOUNT-{conn_id}",
                category=DefectCategory.PHYSICAL_MISMATCH,
                severity=Severity.CRITICAL,
                connection_id=conn_id,
                title=f"接插件有效信号引脚数不一致 ({spec.board_a_ref}: {count_a}P vs {spec.board_b_ref}: {count_b}P)",
                pin_pairs=[
                    f"{spec.board_a_ref}({count_a}P) <-> {spec.board_b_ref}({count_b}P)"
                ],
                evidence=(
                    f"{mating.board_a_name}.{spec.board_a_ref} 过滤屏蔽/机械耳后有效信号引脚为 {count_a} 个，"
                    f"{mating.board_b_name}.{spec.board_b_ref} 为 {count_b} 个，无法实现 1:1 物理对接。"
                ),
                recommendation=(
                    f"核对 {spec.board_a_ref} 与 {spec.board_b_ref} 的封装引脚数及选型是否匹配，"
                    "确保双端有效信号脚数一致。"
                ),
                verdict=Verdict.DETERMINISTIC,
                sources=[_SOURCE_TAG],
            )
        )

    # 2. Pitch consistency (±0.03 mm default)
    if mating.pitch_a_mm is not None and mating.pitch_b_mm is not None:
        pitch_diff = abs(mating.pitch_a_mm - mating.pitch_b_mm)
        if pitch_diff > spec.pitch_tolerance_mm + 1e-9:
            findings.append(
                Finding(
                    id=f"BL-PHYS-PITCH-{conn_id}",
                    category=DefectCategory.PHYSICAL_MISMATCH,
                    severity=Severity.CRITICAL,
                    connection_id=conn_id,
                    title=(
                        f"接插件间距 Pitch 物理不匹配 "
                        f"({mating.pitch_a_mm:.2f}mm vs {mating.pitch_b_mm:.2f}mm)"
                    ),
                    pin_pairs=[
                        (
                            f"{spec.board_a_ref}(pitch={mating.pitch_a_mm:.4f}mm) <-> "
                            f"{spec.board_b_ref}(pitch={mating.pitch_b_mm:.4f}mm)"
                        )
                    ],
                    evidence=(
                        f"{mating.board_a_name}.{spec.board_a_ref} 实测焊盘间距 {mating.pitch_a_mm:.4f} mm，"
                        f"{mating.board_b_name}.{spec.board_b_ref} 实测焊盘间距 {mating.pitch_b_mm:.4f} mm，"
                        f"差值 {pitch_diff:.4f} mm 超出允许容差 ±{spec.pitch_tolerance_mm:.2f} mm。"
                    ),
                    recommendation=(
                        "统一双板接插件封装间距（例如同为 2.54mm 或 2.00mm），"
                        "严禁不同 Pitch 强行直插或压接。"
                    ),
                    verdict=Verdict.DETERMINISTIC,
                    sources=[_SOURCE_TAG],
                )
            )

    # 3. Rigid-body alignment displacement / unmatched orphan pins (B2B modes)
    if spec.mode in (MatingMode.B2B_FACE_TO_FACE, MatingMode.B2B_SAME_ORIENTATION):
        has_unmatched = bool(mating.unmatched_a or mating.unmatched_b)
        disp_exceeded = mating.max_displacement_mm > spec.pad_tolerance_mm + 1e-9
        if has_unmatched or disp_exceeded:
            unmatched_refs, details = _format_unmatched_list(mating)
            total_expected = max(count_a, count_b)
            unmatched_total = len(mating.unmatched_a) + len(mating.unmatched_b)
            is_widespread = len(mating.pin_pairs) < total_expected // 2 or disp_exceeded
            title = (
                "刚体对齐后存在大面积焊盘位移超限，无法完成有效对插"
                if is_widespread
                else "刚体对齐后存在孤立未配对信号焊盘"
            )
            evidence_parts = [
                f"对接模式 {spec.mode.value}（rotation_offset={spec.rotation_offset_deg}°）对齐容差 ±{spec.pad_tolerance_mm:.2f} mm。",
                (
                    f"成功配对 {len(mating.pin_pairs)} 对（最大位移 {mating.max_displacement_mm:.4f} mm），"
                    f"未配对总数 {unmatched_total} 个。"
                ),
            ]
            if details:
                evidence_parts.append("明细：" + "; ".join(details[:8]))
            findings.append(
                Finding(
                    id=f"BL-PHYS-ALIGN-{conn_id}",
                    category=DefectCategory.PHYSICAL_MISMATCH,
                    severity=Severity.CRITICAL,
                    connection_id=conn_id,
                    title=title,
                    pin_pairs=unmatched_refs or [f"{spec.board_a_ref} <-> {spec.board_b_ref}"],
                    evidence=" ".join(evidence_parts),
                    recommendation=(
                        "检查双板接插件相对旋转角度（rotation_offset_deg）、封装行列拓扑及基准定位脚，"
                        f"确认空间投影后所有信号焊盘落在 ±{spec.pad_tolerance_mm:.2f} mm 容差内。"
                    ),
                    verdict=Verdict.DETERMINISTIC,
                    sources=[_SOURCE_TAG],
                )
            )

    return findings
