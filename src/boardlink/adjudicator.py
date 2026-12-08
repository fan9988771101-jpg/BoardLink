"""Deterministic multi-model voting adjudicator and Markdown audit report renderer."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from boardlink.models import (
    AuditReport,
    DefectCategory,
    Finding,
    PinPair,
    Severity,
    Verdict,
)
from boardlink.reviewers.schema import ReviewerOutput

_PAIR_SEP_RE = re.compile(r"\s*(?:<=>|<->|-->|->|↔|==|—|–)\s*")
_PIN_SPLIT_RE = re.compile(r"^([A-Za-z_]*?)(\d+)$")
_REF_PIN_RE = re.compile(
    r"^(?P<ref>[A-Za-z]+\d*)\s*[.:_-]\s*(?:PIN\s*)?(?P<pin>[A-Za-z0-9]+)$",
    re.IGNORECASE,
)
_BOARD_PREFIX_RE = re.compile(
    r"^[^.\s]+\.(?P<ref>[A-Za-z]+\d+)\.(?P<pin>[A-Za-z0-9]+)$"
)
_TRAILING_PAREN_RE = re.compile(r"\s*\([^)]*\)\s*$")

_SEVERITY_RANK: dict[Severity, int] = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.INFO: 3,
}

_VERDICT_RANK: dict[Verdict, int] = {
    Verdict.DETERMINISTIC: 0,
    Verdict.CONFIRMED: 1,
    Verdict.REVIEW_NEEDED: 2,
    Verdict.REJECTED: 3,
}

_CAT_SHORT: dict[DefectCategory, str] = {
    DefectCategory.SPATIAL_MIRROR: "MIRROR",
    DefectCategory.POWER_CONFLICT: "PWR",
    DefectCategory.SIGNAL_LEVEL_DIR: "SIG",
    DefectCategory.BUS_FLOATING: "BUS",
    DefectCategory.PHYSICAL_MISMATCH: "PHYS",
}


def _normalize_endpoint_token(raw: str) -> str:
    text = raw.strip()
    if not text:
        return ""

    # Strip trailing net annotation only when preceded by REF.PIN / REF:PIN (leave J1(8P) intact)
    if re.search(r"[.:]\s*(?:PIN\s*)?[A-Za-z0-9]+\s*\([^)]*\)\s*$", text, re.IGNORECASE):
        text = _TRAILING_PAREN_RE.sub("", text).strip()

    # Strip board prefix like Board1.H1.5 -> H1.5
    m_board = _BOARD_PREFIX_RE.match(text)
    if m_board:
        return f"{m_board.group('ref').upper()}.{m_board.group('pin').upper()}"

    m_rp = _REF_PIN_RE.match(text)
    if m_rp:
        ref = m_rp.group("ref").upper()
        pin = m_rp.group("pin").upper()
        if pin.startswith("PIN") and pin[3:].isdigit():
            pin = pin[3:]
        return f"{ref}.{pin}"

    return re.sub(r"\s+", " ", text.upper())


def canonicalize_pin_pair(raw: str) -> str:
    """Normalize a pin-pair string (`H1.5 <-> H2.5`) while preserving A/B side order."""
    text = raw.strip()
    if not text:
        return ""
    parts = _PAIR_SEP_RE.split(text, maxsplit=1)
    if len(parts) == 2:
        left = _normalize_endpoint_token(parts[0])
        right = _normalize_endpoint_token(parts[1])
        return f"{left} <-> {right}"
    return _normalize_endpoint_token(text)


def _pair_sort_key(pair: str) -> tuple[Any, ...]:
    parts = pair.split(" <-> ", 1)

    def _side_key(side: str) -> tuple[str, int, str, int, str]:
        if "." in side:
            ref, pin = side.split(".", 1)
            m_ref = _PIN_SPLIT_RE.match(ref)
            ref_k = (m_ref.group(1), int(m_ref.group(2)), ref) if m_ref else (ref, 0, ref)
            m_pin = _PIN_SPLIT_RE.match(pin)
            pin_k = (int(m_pin.group(2)), pin) if m_pin else (0, pin)
            return (ref_k[0], ref_k[1], ref_k[2], pin_k[0], pin_k[1])
        return (side, 0, side, 0, side)

    left_k = _side_key(parts[0])
    right_k = _side_key(parts[1]) if len(parts) == 2 else ("", 0, "", 0, "")
    return left_k + right_k


def canonicalize_pin_pairs(pairs: Sequence[str]) -> tuple[str, ...]:
    """Canonicalize, deduplicate, and deterministically sort a list of pin-pair labels."""
    normalized = {canonicalize_pin_pair(p) for p in pairs if str(p).strip()}
    normalized.discard("")
    return tuple(sorted(normalized, key=_pair_sort_key))


def _finding_from_dict(raw: dict[str, Any]) -> Finding:
    return Finding(
        id=str(raw.get("id") or ""),
        category=DefectCategory(str(raw["category"]).lower()),
        severity=Severity(str(raw["severity"]).upper()),
        connection_id=str(raw.get("connection_id") or ""),
        title=str(raw.get("title") or ""),
        pin_pairs=[str(p) for p in (raw.get("pin_pairs") or [])],
        evidence=str(raw.get("evidence") or ""),
        recommendation=str(raw.get("recommendation") or ""),
        verdict=Verdict(str(raw.get("verdict") or Verdict.DETERMINISTIC.value)),
        sources=[str(s) for s in (raw.get("sources") or [])],
    )


def _pin_pair_from_dict(raw: dict[str, Any]) -> PinPair:
    return PinPair(
        connection_id=str(raw.get("connection_id") or ""),
        board_a_ref=str(raw.get("board_a_ref") or ""),
        board_a_pin=str(raw.get("board_a_pin") or ""),
        board_a_net=str(raw.get("board_a_net") or ""),
        board_b_ref=str(raw.get("board_b_ref") or ""),
        board_b_pin=str(raw.get("board_b_pin") or ""),
        board_b_net=str(raw.get("board_b_net") or ""),
        displacement_mm=float(raw.get("displacement_mm") or 0.0),
    )


def load_mate_result(path: str | Path) -> dict[str, Any]:
    """Load `mate_result.json` or `boardlink mate` JSON output into normalized dict."""
    file_path = Path(path).resolve()
    if not file_path.is_file():
        raise FileNotFoundError(f"未找到 mate 结果文件: {file_path}")
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"mate 结果顶层必须为 JSON 对象: {file_path}")

    connections = raw.get("connections")
    pin_pairs: list[PinPair] = []
    det_findings: list[Finding] = []

    if isinstance(connections, list) and connections:
        board_a_names: list[str] = []
        board_b_names: list[str] = []
        for conn in connections:
            if not isinstance(conn, dict):
                continue
            ba = str((conn.get("board_a") or {}).get("name") or "").strip()
            bb = str((conn.get("board_b") or {}).get("name") or "").strip()
            if ba and ba not in board_a_names:
                board_a_names.append(ba)
            if bb and bb not in board_b_names:
                board_b_names.append(bb)
            for pp in conn.get("pin_pairs") or []:
                if isinstance(pp, dict):
                    pin_pairs.append(_pin_pair_from_dict(pp))

        raw_findings = raw.get("findings")
        if isinstance(raw_findings, list):
            det_findings = [_finding_from_dict(f) for f in raw_findings if isinstance(f, dict)]
        else:
            for conn in connections:
                for f in conn.get("findings") or []:
                    if isinstance(f, dict):
                        det_findings.append(_finding_from_dict(f))

        board_a = str(raw.get("board_a") or " / ".join(board_a_names))
        board_b = str(raw.get("board_b") or " / ".join(board_b_names))
        case_name = str(raw.get("case_name") or file_path.stem)
    else:
        ba_obj = raw.get("board_a")
        bb_obj = raw.get("board_b")
        board_a = str(ba_obj.get("name") if isinstance(ba_obj, dict) else (ba_obj or ""))
        board_b = str(bb_obj.get("name") if isinstance(bb_obj, dict) else (bb_obj or ""))
        case_name = str(raw.get("case_name") or raw.get("connection_id") or file_path.stem)
        for pp in raw.get("pin_pairs") or []:
            if isinstance(pp, dict):
                pin_pairs.append(_pin_pair_from_dict(pp))
        for f in raw.get("findings") or []:
            if isinstance(f, dict):
                det_findings.append(_finding_from_dict(f))

    return {
        "case_name": case_name,
        "board_a": board_a,
        "board_b": board_b,
        "pin_pairs": pin_pairs,
        "deterministic_findings": det_findings,
    }


def _merge_unique_texts(items: Sequence[str], *, prefix_tags: Sequence[str] | None = None) -> str:
    seen: set[str] = set()
    parts: list[str] = []
    for idx, text in enumerate(items):
        cleaned = text.strip()
        if not cleaned:
            continue
        tag = prefix_tags[idx] if prefix_tags and idx < len(prefix_tags) else ""
        if cleaned in seen:
            continue
        seen.add(cleaned)
        parts.append(f"[{tag}] {cleaned}" if tag else cleaned)
    return " | ".join(parts)


def adjudicate_reviews(
    mate_data: dict[str, Any],
    reviews: Sequence[ReviewerOutput],
) -> AuditReport:
    """Aggregate deterministic findings and 0..N reviewer reports via hard voting rules."""
    case_name = str(mate_data.get("case_name") or "boardlink_audit")
    board_a = str(mate_data.get("board_a") or "Board_A")
    board_b = str(mate_data.get("board_b") or "Board_B")
    pin_pairs: list[PinPair] = list(mate_data.get("pin_pairs") or [])
    det_findings: list[Finding] = list(mate_data.get("deterministic_findings") or [])

    # Deduplicate reviewers by reviewer_id while preserving order
    reviewer_meta: dict[str, str] = {}
    reviewer_findings_by_id: dict[str, list[Finding]] = {}
    for rev in reviews:
        if rev.reviewer_id not in reviewer_meta:
            reviewer_meta[rev.reviewer_id] = rev.model
            reviewer_findings_by_id[rev.reviewer_id] = []
        reviewer_findings_by_id[rev.reviewer_id].extend(rev.findings)

    reviewer_ids = list(reviewer_meta.keys())
    reviewer_total = len(reviewer_ids)
    if reviewer_total == 0:
        adjudication_mode = "deterministic_only"
    elif reviewer_total == 1:
        adjudication_mode = "single_model"
    else:
        adjudication_mode = "multi_model_majority"

    # Group findings by (connection_id, canonical_pin_pairs, category)
    GroupKey = tuple[str, tuple[str, ...], DefectCategory]
    groups: dict[GroupKey, dict[str, Any]] = {}

    def _get_group(key: GroupKey) -> dict[str, Any]:
        if key not in groups:
            groups[key] = {
                "deterministic": [],
                "by_reviewer": {},
            }
        return groups[key]

    for df in det_findings:
        key: GroupKey = (
            df.connection_id.strip(),
            canonicalize_pin_pairs(df.pin_pairs),
            df.category,
        )
        _get_group(key)["deterministic"].append(df)

    for rid in reviewer_ids:
        for rf in reviewer_findings_by_id[rid]:
            key = (
                rf.connection_id.strip(),
                canonicalize_pin_pairs(rf.pin_pairs),
                rf.category,
            )
            grp = _get_group(key)
            # One reviewer can cast at most one vote per canonical finding key
            if rid not in grp["by_reviewer"]:
                grp["by_reviewer"][rid] = rf

    # Build provisional adjudicated items before assigning deterministic IDs
    raw_adjudicated: list[tuple[Finding, dict[str, Any]]] = []
    for (conn_id, canon_pairs, category), grp in groups.items():
        det_list: list[Finding] = grp["deterministic"]
        by_rev: dict[str, Finding] = grp["by_reviewer"]
        supporting_ids = [rid for rid in reviewer_ids if rid in by_rev]
        vote_count = len(supporting_ids)

        if det_list:
            verdict = Verdict.DETERMINISTIC
            primary_det = det_list[0]
            severity = min(
                (f.severity for f in det_list),
                key=lambda s: _SEVERITY_RANK[s],
            )
            title = primary_det.title
            sources: list[str] = []
            for df in det_list:
                for src in df.sources:
                    if src not in sources:
                        sources.append(src)
            for rid in supporting_ids:
                if rid not in sources:
                    sources.append(rid)

            ev_texts = [df.evidence for df in det_list] + [
                by_rev[rid].evidence for rid in supporting_ids
            ]
            ev_tags = ["deterministic"] * len(det_list) + supporting_ids
            evidence = _merge_unique_texts(ev_texts, prefix_tags=ev_tags)

            rec_texts = [df.recommendation for df in det_list] + [
                by_rev[rid].recommendation for rid in supporting_ids
            ]
            recommendation = _merge_unique_texts(rec_texts)
            finding_id = primary_det.id
        else:
            if reviewer_total == 1:
                verdict = Verdict.CONFIRMED
            elif vote_count >= 2:
                verdict = Verdict.CONFIRMED
            else:
                verdict = Verdict.REVIEW_NEEDED

            rev_list = [by_rev[rid] for rid in supporting_ids]
            severity = min(
                (f.severity for f in rev_list),
                key=lambda s: _SEVERITY_RANK[s],
            )
            title = rev_list[0].title
            sources = list(supporting_ids)
            evidence = _merge_unique_texts(
                [f.evidence for f in rev_list], prefix_tags=supporting_ids
            )
            recommendation = _merge_unique_texts(
                [f.recommendation for f in rev_list], prefix_tags=supporting_ids
            )
            finding_id = ""

        finding = Finding(
            id=finding_id,
            category=category,
            severity=severity,
            connection_id=conn_id,
            title=title,
            pin_pairs=list(canon_pairs),
            evidence=evidence,
            recommendation=recommendation,
            verdict=verdict,
            sources=sources,
        )
        vote_row = {
            "finding_id": finding_id,
            "connection_id": conn_id,
            "pin_pairs": list(canon_pairs),
            "category": category.value,
            "severity": severity.value,
            "title": title,
            "deterministic_hit": bool(det_list),
            "votes": {rid: (rid in by_rev) for rid in reviewer_ids},
            "supporting_models": [reviewer_meta[rid] for rid in supporting_ids],
            "vote_count": vote_count,
            "reviewer_total": reviewer_total,
            "vote_ratio": f"{vote_count}/{reviewer_total}",
            "verdict": verdict.value,
            "allow_writeback": finding.allow_writeback,
        }
        raw_adjudicated.append((finding, vote_row))

    raw_adjudicated.sort(
        key=lambda item: (
            _VERDICT_RANK[item[0].verdict],
            _SEVERITY_RANK[item[0].severity],
            item[0].connection_id,
            tuple(_pair_sort_key(p) for p in item[0].pin_pairs),
            item[0].category.value,
        )
    )

    adj_seq = 1
    adjudicated_findings: list[Finding] = []
    vote_matrix: list[dict[str, Any]] = []
    for finding, vote_row in raw_adjudicated:
        if not finding.id:
            cat_tag = _CAT_SHORT.get(finding.category, "GEN")
            finding.id = f"BL-ADJ-{cat_tag}-{adj_seq:03d}"
            vote_row["finding_id"] = finding.id
            adj_seq += 1
        adjudicated_findings.append(finding)
        vote_matrix.append(vote_row)

    verdict_summary = {
        v.value: sum(1 for f in adjudicated_findings if f.verdict == v)
        for v in (Verdict.DETERMINISTIC, Verdict.CONFIRMED, Verdict.REVIEW_NEEDED, Verdict.REJECTED)
    }

    metadata: dict[str, Any] = {
        "schema_version": "1.0",
        "adjudication_mode": adjudication_mode,
        "reviewers": [
            {"reviewer_id": rid, "model": reviewer_meta[rid]} for rid in reviewer_ids
        ],
        "reviewer_count": reviewer_total,
        "verdict_summary": verdict_summary,
        "writeback_allowed_count": sum(1 for f in adjudicated_findings if f.allow_writeback),
        "vote_matrix": vote_matrix,
    }

    return AuditReport(
        case_name=case_name,
        board_a=board_a,
        board_b=board_b,
        pin_pairs=pin_pairs,
        findings=adjudicated_findings,
        metadata=metadata,
    )


def render_audit_report_markdown(report: AuditReport) -> str:
    """Render a human-readable Markdown interconnect audit report with voting matrix."""
    meta = report.metadata or {}
    reviewers = meta.get("reviewers") or []
    reviewer_ids = [str(r["reviewer_id"]) for r in reviewers]
    model_by_id = {str(r["reviewer_id"]): str(r.get("model") or r["reviewer_id"]) for r in reviewers}
    adjudication_mode = str(
        meta.get("adjudication_mode")
        or (
            "deterministic_only"
            if len(reviewers) == 0
            else ("single_model" if len(reviewers) == 1 else "multi_model_majority")
        )
    )
    mode_label = {
        "deterministic_only": "仅确定性规则预检",
        "single_model": "单模型默认审查（直接裁决为 CONFIRMED 允许写回）",
        "multi_model_majority": "多模型独立盲审多数决（>=2 票 CONFIRMED，单票降级 REVIEW_NEEDED）",
    }.get(adjudication_mode, adjudication_mode)
    verdict_summary = meta.get("verdict_summary") or {}
    vote_matrix = meta.get("vote_matrix") or []

    lines: list[str] = [
        f"# BoardLink 多板互联防呆审查报告 — {report.case_name}",
        "",
        "## 1. 审查概览",
        "",
        f"- **工程对插关系**：`{report.board_a}` ↔ `{report.board_b}`",
        f"- **物理映射引脚数**：{len(report.pin_pairs)} 对",
        f"- **裁决模式**：`{adjudication_mode}` — {mode_label}",
        f"- **参评审委模型**：{len(reviewers)} 位"
        + (
            "（"
            + "、".join(f"`{r['reviewer_id']}`: `{r['model']}`" for r in reviewers)
            + "）"
            if reviewers
            else "（仅确定性规则）"
        ),
        (
            f"- **裁决分布**："
            f"`DETERMINISTIC`={verdict_summary.get('DETERMINISTIC', 0)}，"
            f"`CONFIRMED`={verdict_summary.get('CONFIRMED', 0)}，"
            f"`REVIEW_NEEDED`={verdict_summary.get('REVIEW_NEEDED', 0)}，"
            f"允许写回（M5）={report.confirmed_count} 条"
        ),
        "",
        "## 2. 审委投票汇总矩阵",
        "",
    ]

    if not vote_matrix:
        lines.append("本次审查未检出任何物理或电气缺陷（0 缺陷 / 0 误报）。")
        lines.append("")
    else:
        header = [
            "编号",
            "连接",
            "引脚对",
            "类别",
            "严重度",
            "确定性规则",
            *reviewer_ids,
            "票数",
            "最终裁决",
            "允许写回",
        ]
        align = ["---"] * len(header)
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join(align) + " |")

        for row in vote_matrix:
            votes_map = row.get("votes") or {}
            rev_cells = ["✅" if votes_map.get(rid) else "—" for rid in reviewer_ids]
            det_cell = "✅" if row.get("deterministic_hit") else "—"
            writeback_cell = "是" if row.get("allow_writeback") else "否（禁止写回）"
            pairs_cell = ", ".join(row.get("pin_pairs") or [])
            cells = [
                f"`{row['finding_id']}`",
                f"`{row['connection_id']}`",
                pairs_cell,
                f"`{row['category']}`",
                f"**{row['severity']}**",
                det_cell,
                *rev_cells,
                str(row.get("vote_ratio", "0/0")),
                f"`{row['verdict']}`",
                writeback_cell,
            ]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")

    lines.extend(["## 3. 缺陷详情与证据", ""])
    if not report.findings:
        lines.append("无缺陷项需要人工或工程处理。")
        lines.append("")
    else:
        for f in report.findings:
            wb = "允许写回" if f.allow_writeback else "禁止写回（仅人工复核）"
            source_labels = [
                f"`{s} ({model_by_id[s]})`" if s in model_by_id else f"`{s}`"
                for s in f.sources
            ]
            lines.extend(
                [
                    f"### [{f.verdict.value}] `{f.id}` — {f.title}",
                    "",
                    f"- **类别 / 严重度**：`{f.category.value}` / **{f.severity.value}**",
                    f"- **所属连接**：`{f.connection_id}`",
                    f"- **涉及引脚对**：{', '.join(f'`{p}`' for p in f.pin_pairs)}",
                    f"- **检出模型与规则来源**：{', '.join(source_labels)}",
                    f"- **写回策略**：{wb}",
                    f"- **网表证据**：{f.evidence}",
                    f"- **修复建议**：{f.recommendation}",
                    "",
                ]
            )

    if report.pin_pairs:
        lines.extend(
            [
                "## 4. 物理引脚映射明细",
                "",
                "| 连接 | Board A 引脚 | Board A 网络 | Board B 引脚 | Board B 网络 | 位移 (mm) |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for p in report.pin_pairs:
            lines.append(
                f"| `{p.connection_id}` | `{p.board_a_ref}.{p.board_a_pin}` | "
                f"`{p.board_a_net or 'NC'}` | `{p.board_b_ref}.{p.board_b_pin}` | "
                f"`{p.board_b_net or 'NC'}` | {p.displacement_mm:.4f} |"
            )
        lines.append("")

    return "\n".join(lines)


__all__ = [
    "adjudicate_reviews",
    "canonicalize_pin_pair",
    "canonicalize_pin_pairs",
    "load_mate_result",
    "render_audit_report_markdown",
]
