"""Schematic annotation writeback engine for JLCEDA Pro (`lceda-pro`).

Safety gates enforced here:
1. Verdict gate: ONLY findings with `verdict` in `{"DETERMINISTIC", "CONFIRMED"}` and
   `allow_writeback != False` are written back. `REVIEW_NEEDED` and `REJECTED` are blocked.
2. Default in-place writeback + `cases/` protection: omitting `--out-project` writes directly
   to the target `.eprj3` project (supporting one-click `--clean` after fixes), while strictly
   blocking in-place mutation of any project under the frozen `cases/` benchmark directory.
   Passing `--out-project` preserves Copy-on-Write isolation on a fresh project copy.
3. Live user-session reuse: if the target project is already open in a desktop `origin: "user"`
   session, `invoke` reuses that live session for WYSIWYG annotation (and NEVER closes it).
4. Highlighted colors & page-wide anti-overlap layout: `CRITICAL`/`HIGH` annotations use
   deep red (`#D92B2B`) and `MEDIUM` uses orange-red (`#D97706`) via `SCH_SourcePrimitiveText.add`
   + `SCH_PrimitiveText.modify(..., { textColor })` + `SCH_Document.save()`, positioned cleanly
   below the entire schematic circuit bounding box so annotations never cross symbols or GND flags.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from boardlink.eda_cli.bridge import EdaCliBridge, to_posix_path
from boardlink.geometry.discover import discover_mating_config
from boardlink.geometry.spec import MatingConfig, load_mating_config
from boardlink.parser.eprj3 import _resolve_project_paths
from boardlink.parser.stream import DocumentBlock, parse_record_stream

BOARDLINK_TEXT_PREFIX = "[BoardLink]"
ALLOWED_WRITEBACK_VERDICTS = frozenset({"DETERMINISTIC", "CONFIRMED"})

SEVERITY_COLOR_MAP: dict[str, str] = {
    "CRITICAL": "#D92B2B",
    "HIGH": "#D92B2B",
    "MEDIUM": "#D97706",
    "INFO": "#2563EB",
}
DEFAULT_ANNOTATION_COLOR = "#D92B2B"

_DEFAULT_BBOX = (-20.0, -40.0, 20.0, 40.0)
_LINE_SPACING_UNITS = 20.0  # 20 * 10 mil = 200 mil (5.08 mm) vertical spacing
_PREFERRED_CLEARANCE_UNITS = 35.0
_MIN_CLEARANCE_UNITS = 20.0
_TITLE_BLOCK_MARGIN_UNITS = 8.0
_MIN_SAFE_X_UNITS = 30.0
_MIN_SAFE_Y_UNITS = 200.0


def color_for_severity(severity: str) -> str:
    """Return the schematic annotation hex color for a defect `severity`."""
    return SEVERITY_COLOR_MAP.get(str(severity).strip().upper(), DEFAULT_ANNOTATION_COLOR)


@dataclass(frozen=True)
class WritebackRemoval:
    """Existing `[BoardLink]` TEXT primitive scheduled for idempotent removal."""

    schematic_name: str
    page_name: str
    esch2_path: str
    primitive_id: str
    text: str


@dataclass(frozen=True)
class WritebackAddition:
    """New `[BoardLink]` TEXT annotation scheduled below the schematic circuit body."""

    finding_id: str
    verdict: str
    severity: str
    connection_id: str
    board_name: str
    refdes: str
    schematic_name: str
    page_name: str
    esch2_path: str
    text: str
    x: float
    y: float
    rotation: float = 0.0
    color: str = DEFAULT_ANNOTATION_COLOR


@dataclass(frozen=True)
class TargetPageInfo:
    """Resolved schematic page metadata, connectors, and circuit bounding box."""

    schematic_name: str
    page_name: str
    esch2_path: Path
    board_title: str | None
    connectors: dict[str, tuple[float, float, tuple[float, float, float, float]]]
    existing_boardlink_texts: list[tuple[str, str]]  # [(primitive_id, value), ...]
    circuit_bbox: tuple[float, float, float, float] | None = None
    title_block_top_y: float = 0.0


@dataclass
class WritebackProjectPlan:
    """Writeback execution plan for one `.eprj3` project (in-place or copy)."""

    source_root: Path
    source_manifest: Path
    copy_root: Path
    copy_manifest: Path
    manifest_json_path: Path
    script_js_path: Path
    in_place: bool = False
    removals: list[WritebackRemoval] = field(default_factory=list)
    additions: list[WritebackAddition] = field(default_factory=list)
    modified_esch2_files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def filter_writeback_findings(
    report_data: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Filter `audit_report.json` findings through the strict writeback verdict gate.

    Only `DETERMINISTIC` and `CONFIRMED` findings with `allow_writeback != False` pass.
    Any `REVIEW_NEEDED` or `REJECTED` item is strictly blocked and counted in `gating`.
    """
    raw_findings = report_data.get("findings")
    if not isinstance(raw_findings, list):
        raise ValueError("审查报告缺少有效的 findings 数组。")  # noqa: TRY004

    eligible: list[dict[str, Any]] = []
    skipped_by_verdict: dict[str, int] = {}
    skipped_ids: list[str] = []

    for idx, item in enumerate(raw_findings):
        if not isinstance(item, dict):
            continue
        fid = str(item.get("id") or f"FINDING-{idx + 1}")
        verdict = str(item.get("verdict") or "").strip().upper()
        allow_flag = item.get("allow_writeback")

        if verdict in ALLOWED_WRITEBACK_VERDICTS and allow_flag is not False:
            eligible.append(item)
        else:
            key = verdict or "UNKNOWN"
            if verdict in ALLOWED_WRITEBACK_VERDICTS and allow_flag is False:
                key = f"{verdict}(allow_writeback=false)"
            skipped_by_verdict[key] = skipped_by_verdict.get(key, 0) + 1
            skipped_ids.append(fid)

    gating = {
        "total_findings": len(raw_findings),
        "eligible_count": len(eligible),
        "skipped_count": len(skipped_ids),
        "skipped_by_verdict": skipped_by_verdict,
        "skipped_finding_ids": skipped_ids,
    }
    return eligible, gating


def _is_relative_to(path: Path, other: Path) -> bool:
    try:
        path.resolve().relative_to(other.resolve())
        return True
    except ValueError:
        return False


def _is_under_cases_dir(path: Path) -> bool:
    return any(part.lower() == "cases" for part in path.resolve().parts)


def _validate_copy_target(source_root: Path, copy_dir: Path) -> None:
    src = source_root.resolve()
    dst = copy_dir.resolve()
    if dst == src:
        raise ValueError(
            f"安全门禁拦截：--out-project 不能与源工程目录相同 ({dst})，禁止直接覆盖基准工程。"
        )
    if _is_relative_to(dst, src) or _is_relative_to(src, dst):
        raise ValueError(
            f"安全门禁拦截：--out-project ({dst}) 与源工程目录 ({src}) 存在包含关系，拒绝写入。"
        )
    if _is_under_cases_dir(dst):
        raise ValueError(
            f"安全门禁拦截：禁止将写回副本目录置于 cases/ 基准目录下 ({dst})。"
        )


def _validate_inplace_target(source_root: Path) -> None:
    if _is_under_cases_dir(source_root):
        raise ValueError(
            f"安全门禁拦截：严禁对仓库冻结基准目录 cases/ 下的工程执行原地写回 ({source_root.resolve()})，"
            "请通过 --out-project 指定独立副本目录。"
        )


def prepare_project_copy(source_root: Path, copy_dir: Path) -> tuple[Path, Path]:
    """Copy source `.eprj3` project to `copy_dir` (or reuse an existing copy for idempotency)."""
    _validate_copy_target(source_root, copy_dir)
    copy_dir = copy_dir.resolve()
    copy_dir.mkdir(parents=True, exist_ok=True)

    existing_manifests = sorted(copy_dir.glob("*.eprj3"))
    if not existing_manifests:
        shutil.copytree(source_root.resolve(), copy_dir, dirs_exist_ok=True)
        existing_manifests = sorted(copy_dir.glob("*.eprj3"))
        if not existing_manifests:
            raise FileNotFoundError(f"复制工程后未找到 .eprj3 清单文件: {copy_dir}")

    return copy_dir, existing_manifests[0]


def _extract_symbol_bboxes(
    blocks: list[DocumentBlock],
) -> tuple[dict[str, tuple[float, float, float, float]], dict[str, dict[str, Any]]]:
    bboxes: dict[str, tuple[float, float, float, float]] = {}
    meta_by_uuid: dict[str, dict[str, Any]] = {}
    for blk in blocks:
        if blk.doc_type != "SYMBOL":
            continue
        meta_by_uuid[blk.uuid] = blk.meta
        parts = blk.records_of_type("PART")
        if not parts:
            continue
        raw_bbox = parts[0][1].get("BBOX")
        if isinstance(raw_bbox, list) and len(raw_bbox) >= 4:
            try:
                nums = tuple(float(raw_bbox[i]) for i in range(4))
                xs = (nums[0], nums[2])
                ys = (nums[1], nums[3])
                bboxes[blk.uuid] = (min(xs), min(ys), max(xs), max(ys))
            except (TypeError, ValueError):
                continue
    return bboxes, meta_by_uuid


def _transform_symbol_bbox(
    cx: float,
    cy: float,
    bbox: tuple[float, float, float, float],
    rotation_deg: float,
    mirror: Any,
) -> tuple[float, float, float, float]:
    min_x, min_y, max_x, max_y = bbox
    corners = [(min_x, min_y), (min_x, max_y), (max_x, min_y), (max_x, max_y)]
    mirrored = bool(mirror) and str(mirror).strip().lower() not in ("0", "false", "none")
    rad = math.radians(rotation_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    xs: list[float] = []
    ys: list[float] = []
    for lx, ly in corners:
        if mirrored:
            lx = -lx
        rx = lx * cos_a - ly * sin_a
        ry = lx * sin_a + ly * cos_a
        xs.append(cx + rx)
        ys.append(cy + ry)
    return min(xs), min(ys), max(xs), max(ys)


def _is_drawing_frame_component(
    cattrs: dict[str, dict[str, Any]],
    sym_meta: dict[str, Any],
    bbox: tuple[float, float, float, float] | None,
) -> bool:
    if sym_meta.get("symbolType") == 20:
        return True
    title = str(sym_meta.get("title") or "").lower()
    if "drawing-symbol" in title or "drawing_symbol" in title or "titleblock" in title:
        return True
    if "Border" in cattrs or "Title Block" in cattrs or "Size" in cattrs:
        return True
    if bbox is not None:
        span_x = abs(bbox[2] - bbox[0])
        span_y = abs(bbox[3] - bbox[1])
        has_ref = bool(str((cattrs.get("Designator") or {}).get("value") or "").strip())
        has_name = bool(str((cattrs.get("Name") or {}).get("value") or "").strip())
        if not has_ref and not has_name and (span_x > 500.0 or span_y > 300.0):
            return True
    return False


def _scan_esch2_page(
    esch2_path: Path,
    *,
    schematic_name: str,
    page_name: str,
    board_title: str | None,
) -> TargetPageInfo:
    blocks = parse_record_stream(esch2_path)
    symbol_bboxes, symbol_meta = _extract_symbol_bboxes(blocks)

    connectors: dict[str, tuple[float, float, tuple[float, float, float, float]]] = {}
    existing_texts: list[tuple[str, str]] = []
    circuit_xs: list[float] = []
    circuit_ys: list[float] = []
    title_block_top_y = 0.0

    for blk in blocks:
        if blk.doc_type != "SCH_PAGE":
            continue
        attrs_by_parent: dict[str, dict[str, dict[str, Any]]] = {}
        for _aid, adata in blk.records_of_type("ATTR"):
            pid = str(adata.get("parentId") or "").strip()
            key = str(adata.get("key") or "").strip()
            if pid and key:
                attrs_by_parent.setdefault(pid, {})[key] = adata

        frame_comp_ids: set[str] = set()
        for comp_id, cdata in blk.records_of_type("COMPONENT"):
            cattrs = attrs_by_parent.get(comp_id, {})
            sym_uuid = str((cattrs.get("Symbol") or {}).get("value") or "").strip()
            raw_bbox = symbol_bboxes.get(sym_uuid)
            smeta = symbol_meta.get(sym_uuid, {})

            try:
                cx = float(cdata.get("x", 0.0))
                cy = float(cdata.get("y", 0.0))
            except (TypeError, ValueError):
                cx, cy = 0.0, 0.0
            try:
                rot = float(cdata.get("rotation", 0.0) or 0.0)
            except (TypeError, ValueError):
                rot = 0.0

            if _is_drawing_frame_component(cattrs, smeta, raw_bbox):
                frame_comp_ids.add(comp_id)
                if raw_bbox is not None:
                    tb_box = _transform_symbol_bbox(cx, cy, raw_bbox, rot, cdata.get("mirror"))
                    # Title block sits along bottom edge of A4/A3 drawing border (e.g. y=7..190.5)
                    if tb_box[3] <= 260.0:
                        title_block_top_y = max(title_block_top_y, tb_box[3])
                continue

            bbox = raw_bbox or _DEFAULT_BBOX
            world_box = _transform_symbol_bbox(cx, cy, bbox, rot, cdata.get("mirror"))
            circuit_xs.extend([world_box[0], world_box[2]])
            circuit_ys.extend([world_box[1], world_box[3]])

            refdes = str((cattrs.get("Designator") or {}).get("value") or "").strip()
            if refdes and not refdes.endswith("?"):
                connectors[refdes] = (cx, cy, bbox)

        # Include wires, buses, junctions, no-connects, and graphical primitives in circuit bbox
        for _wid, wdata in blk.records_of_type("WIRE"):
            for pt in wdata.get("line") or []:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    try:
                        circuit_xs.append(float(pt[0]))
                        circuit_ys.append(float(pt[1]))
                    except (TypeError, ValueError):
                        continue

        for rtype in ("BUS", "POLYLINE", "LINE", "ARC", "CIRCLE", "RECT", "JUNCTION", "NOCONNECT"):
            for _rid, rdata in blk.records_of_type(rtype):
                if isinstance(rdata.get("line"), list):
                    for pt in rdata["line"]:
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                            try:
                                circuit_xs.append(float(pt[0]))
                                circuit_ys.append(float(pt[1]))
                            except (TypeError, ValueError):
                                continue
                if rdata.get("x") is not None and rdata.get("y") is not None:
                    try:
                        circuit_xs.append(float(rdata["x"]))
                        circuit_ys.append(float(rdata["y"]))
                    except (TypeError, ValueError):
                        pass

        # Include net labels, power names, designators, and component labels
        for _aid, adata in blk.records_of_type("ATTR"):
            pid = str(adata.get("parentId") or "").strip()
            if pid in frame_comp_ids:
                continue
            if adata.get("x") is None or adata.get("y") is None:
                continue
            key = str(adata.get("key") or "").strip()
            val = str(adata.get("value") or "").strip()
            if key in ("NET", "Net", "Global Net Name", "Designator", "Name", "Value") and val:
                try:
                    circuit_xs.append(float(adata["x"]))
                    circuit_ys.append(float(adata["y"]))
                except (TypeError, ValueError):
                    pass

        for tid, tdata in blk.records_of_type("TEXT"):
            val = str(tdata.get("value") or "")
            if val.startswith(BOARDLINK_TEXT_PREFIX):
                existing_texts.append((tid, val))
                continue
            if tdata.get("x") is not None and tdata.get("y") is not None:
                try:
                    circuit_xs.append(float(tdata["x"]))
                    circuit_ys.append(float(tdata["y"]))
                except (TypeError, ValueError):
                    pass

    circuit_bbox = (
        (min(circuit_xs), min(circuit_ys), max(circuit_xs), max(circuit_ys))
        if circuit_xs and circuit_ys
        else None
    )

    return TargetPageInfo(
        schematic_name=schematic_name,
        page_name=page_name,
        esch2_path=esch2_path,
        board_title=board_title,
        connectors=connectors,
        existing_boardlink_texts=existing_texts,
        circuit_bbox=circuit_bbox,
        title_block_top_y=title_block_top_y,
    )


def _discover_project_pages(project_root: Path, manifest_path: Path) -> list[TargetPageInfo]:
    """Enumerate all schematic pages defined in an `.eprj3` manifest and parse their anchors/texts."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    profile = manifest.get("profile") or {}
    boards = profile.get("boards") or {}
    schematics = profile.get("schematics") or {}
    sheets = profile.get("sheets") or {}

    board_title_by_uuid: dict[str, str] = {}
    if isinstance(boards, dict):
        for buuid, bentry in boards.items():
            if isinstance(bentry, dict):
                uid = str(bentry.get("uuid") or buuid).strip()
                title = str(bentry.get("title") or uid).strip()
                board_title_by_uuid[uid] = title

    sheets_by_sch: dict[str, list[tuple[int, str]]] = {}
    if isinstance(sheets, dict):
        for sh_entry in sheets.values():
            if not isinstance(sh_entry, dict):
                continue
            sch_uuid = str(sh_entry.get("schematic_uuid") or "").strip()
            title = str(sh_entry.get("title") or "").strip()
            z_raw = sh_entry.get("zIndex")
            z_idx = int(z_raw) if isinstance(z_raw, (int, float)) else 0
            if sch_uuid and title:
                sheets_by_sch.setdefault(sch_uuid, []).append((z_idx, title))

    pages: list[TargetPageInfo] = []
    seen_files: set[Path] = set()
    if isinstance(schematics, dict):
        for sch_key, s_entry in schematics.items():
            if not isinstance(s_entry, dict):
                continue
            sch_uuid = str(s_entry.get("uuid") or sch_key).strip()
            sch_name = str(s_entry.get("name") or "").strip()
            if not sch_name:
                continue
            board_uuid = str(s_entry.get("board") or "").strip()
            board_title = board_title_by_uuid.get(board_uuid)
            sch_dir = project_root / "sch" / sch_name
            if not sch_dir.is_dir():
                continue

            sheet_list = sorted(sheets_by_sch.get(sch_uuid, []), key=lambda x: (x[0], x[1]))
            if sheet_list:
                for _z, page_title in sheet_list:
                    esch2 = sch_dir / f"{page_title}.esch2"
                    if esch2.is_file() and esch2 not in seen_files:
                        seen_files.add(esch2)
                        pages.append(
                            _scan_esch2_page(
                                esch2,
                                schematic_name=sch_name,
                                page_name=page_title,
                                board_title=board_title,
                            )
                        )
            else:
                for esch2 in sorted(sch_dir.glob("*.esch2")):
                    if esch2 not in seen_files:
                        seen_files.add(esch2)
                        pages.append(
                            _scan_esch2_page(
                                esch2,
                                schematic_name=sch_name,
                                page_name=esch2.stem,
                                board_title=board_title,
                            )
                        )

    return pages


def _find_target_page(
    pages: list[TargetPageInfo],
    *,
    board_name: str | None,
    refdes: str,
) -> TargetPageInfo:
    if board_name:
        target = board_name.strip().lower()
        board_pages = [
            p for p in pages if p.board_title and p.board_title.strip().lower() == target
        ]
    else:
        board_pages = pages

    for p in board_pages:
        if refdes in p.connectors:
            return p

    # Fallback: search across all pages in case board metadata is partial
    for p in pages:
        if refdes in p.connectors:
            return p

    raise KeyError(
        f"未在工程原理图中找到目标接插件位号 {refdes!r}"
        + (f"（子板 {board_name!r}）" if board_name else "")
    )


def _format_annotation_text(finding: dict[str, Any]) -> str:
    fid = str(finding.get("id") or "BL-ADJ").strip()
    verdict = str(finding.get("verdict") or "CONFIRMED").strip().upper()
    severity = str(finding.get("severity") or "HIGH").strip().upper()
    raw_title = str(finding.get("title") or "").strip()
    single_line_title = re.sub(r"\s+", " ", raw_title)
    raw_pins = finding.get("pin_pairs") or []
    pins_str = ", ".join(str(p).strip() for p in raw_pins if str(p).strip())
    if pins_str:
        return f"{BOARDLINK_TEXT_PREFIX}[{verdict}][{severity}] {fid}: {single_line_title} ({pins_str})"
    return f"{BOARDLINK_TEXT_PREFIX}[{verdict}][{severity}] {fid}: {single_line_title}"


def _layout_annotations_for_page(
    *,
    circuit_bbox: tuple[float, float, float, float] | None,
    title_block_top_y: float,
    fallback_anchor: tuple[float, float, tuple[float, float, float, float]],
    count: int,
) -> list[tuple[float, float]]:
    """Place stacked annotations in the whitespace strictly below the entire page circuit."""
    if count <= 0:
        return []

    if circuit_bbox is not None:
        c_min_x, c_min_y, _c_max_x, c_max_y = circuit_bbox
    else:
        comp_x, comp_y, bbox = fallback_anchor
        c_min_x = comp_x + bbox[0]
        c_min_y = comp_y + bbox[1]
        c_max_y = comp_y + bbox[3]

    anchor_x = round(max(_MIN_SAFE_X_UNITS, c_min_x), 2)
    stack_span = max(0, count - 1) * _LINE_SPACING_UNITS
    safe_floor_y = (
        title_block_top_y + _TITLE_BLOCK_MARGIN_UNITS
        if title_block_top_y > 0.0
        else _MIN_SAFE_Y_UNITS
    )

    pref_start_y = c_min_y - _PREFERRED_CLEARANCE_UNITS
    if (pref_start_y - stack_span) >= safe_floor_y:
        start_y = pref_start_y
        return [(anchor_x, round(start_y - idx * _LINE_SPACING_UNITS, 2)) for idx in range(count)]

    # Tighten clearance slightly if it still avoids both the circuit bottom and the title block
    min_start_y = c_min_y - _MIN_CLEARANCE_UNITS
    if (min_start_y - stack_span) >= safe_floor_y:
        available_clearance = (c_min_y - safe_floor_y) - stack_span
        clearance = min(_PREFERRED_CLEARANCE_UNITS, available_clearance)
        start_y = c_min_y - clearance
        return [(anchor_x, round(start_y - idx * _LINE_SPACING_UNITS, 2)) for idx in range(count)]

    # Fallback above the entire circuit bounding box if bottom whitespace is insufficient
    return [
        (
            anchor_x,
            round(c_max_y + _PREFERRED_CLEARANCE_UNITS + (count - 1 - idx) * _LINE_SPACING_UNITS, 2),
        )
        for idx in range(count)
    ]


def render_writeback_js(
    removals: list[WritebackRemoval],
    additions: list[WritebackAddition],
    *,
    close_tabs: bool = True,
) -> str:
    """Render an async JLCEDA Pro `invoke` JS script with colored annotations and persist barriers."""
    plan_payload = {
        "closeTabs": close_tabs,
        "removals": [
            {
                "schematicName": r.schematic_name,
                "pageName": r.page_name,
                "primitiveId": r.primitive_id,
                "text": r.text,
            }
            for r in removals
        ],
        "additions": [
            {
                "findingId": a.finding_id,
                "severity": a.severity,
                "color": a.color,
                "refdes": a.refdes,
                "schematicName": a.schematic_name,
                "pageName": a.page_name,
                "text": a.text,
                "x": a.x,
                "y": a.y,
                "rotation": a.rotation,
            }
            for a in additions
        ],
    }
    plan_json = json.dumps(plan_payload, ensure_ascii=False, indent=2)

    return f"""// Auto-generated by BoardLink writeback engine.
// Verified against JLCEDA Pro v4.1.126:
// - Remove & base add: eda.sch_SourcePrimitiveText.add / remove + waitForPersistReady
// - Highlight text color: eda.dmt_EditorControl.openDocument + eda.sch_PrimitiveText.modify({{ textColor }}) + eda.sch_Document.save()
const PLAN = {plan_json};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

let projectInfo = null;
for (let elapsed = 0; elapsed < 30000; elapsed += 300) {{
  const info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && info.uuid) {{
    projectInfo = info;
    break;
  }}
  await sleep(300);
}}
if (!projectInfo || !projectInfo.uuid) {{
  throw new Error('NO_CURRENT_PROJECT: dmt_Project.getCurrentProjectInfo returned empty within 30000ms');
}}
const projectId = projectInfo.uuid;

const ready = await eda.dmt_Project.waitForReady(projectId, 60000);
if (!ready) {{
  throw new Error('PROJECT_NOT_READY: dmt_Project.waitForReady returned false');
}}

let schematics = [];
for (let elapsed = 0; elapsed < 15000; elapsed += 300) {{
  const items = await eda.dmt_Schematic.getAllSchematicsInfo();
  if (Array.isArray(items) && items.length > 0) {{
    schematics = items;
    break;
  }}
  await sleep(300);
}}
if (!Array.isArray(schematics) || schematics.length === 0) {{
  throw new Error('NO_SCHEMATICS: dmt_Schematic.getAllSchematicsInfo returned empty within 15000ms');
}}

const pageUuidByKey = new Map();
for (const sch of schematics || []) {{
  for (const pg of sch.page || []) {{
    pageUuidByKey.set(`${{sch.name}}::${{pg.name}}`, pg.uuid);
  }}
}}

const extractPrimitiveId = (val) => {{
  if (typeof val === 'string') return val;
  if (val && typeof val === 'object' && val.primitiveId) return String(val.primitiveId);
  return '';
}};

const removed = [];
for (const item of PLAN.removals) {{
  const pageKey = `${{item.schematicName}}::${{item.pageName}}`;
  if (!pageUuidByKey.has(pageKey)) {{
    throw new Error(`PAGE_NOT_FOUND: ${{pageKey}}`);
  }}
  const res = await eda.sch_SourcePrimitiveText.remove({{
    projectId,
    schematicName: item.schematicName,
    pageName: item.pageName,
    primitiveId: item.primitiveId,
  }});
  if (!res || !res.ok) {{
    const code = res && res.error ? res.error.code : 'UNKNOWN';
    const msg = res && res.error ? res.error.message : 'remove failed';
    throw new Error(`REMOVE_FAILED [${{code}}]: ${{msg}} (id=${{item.primitiveId}})`);
  }}
  removed.push({{
    schematicName: item.schematicName,
    pageName: item.pageName,
    primitiveId: extractPrimitiveId(res.value) || item.primitiveId,
  }});
}}

const added = [];
const addedByPage = new Map();
for (const item of PLAN.additions) {{
  const pageKey = `${{item.schematicName}}::${{item.pageName}}`;
  if (!pageUuidByKey.has(pageKey)) {{
    throw new Error(`PAGE_NOT_FOUND: ${{pageKey}}`);
  }}
  const res = await eda.sch_SourcePrimitiveText.add({{
    projectId,
    schematicName: item.schematicName,
    pageName: item.pageName,
    text: item.text,
    x: item.x,
    y: item.y,
    rotation: item.rotation,
  }});
  if (!res || !res.ok) {{
    const code = res && res.error ? res.error.code : 'UNKNOWN';
    const msg = res && res.error ? res.error.message : 'add failed';
    throw new Error(`ADD_FAILED [${{code}}]: ${{msg}} (finding=${{item.findingId}})`);
  }}
  const primId = extractPrimitiveId(res.value);
  if (!primId) {{
    throw new Error(`ADD_MISSING_ID: missing primitiveId for finding=${{item.findingId}}`);
  }}
  const record = {{
    findingId: item.findingId,
    severity: item.severity,
    color: item.color,
    refdes: item.refdes,
    schematicName: item.schematicName,
    pageName: item.pageName,
    primitiveId: primId,
    x: item.x,
    y: item.y,
    text: item.text,
  }};
  added.push(record);
  if (!addedByPage.has(pageKey)) addedByPage.set(pageKey, []);
  addedByPage.get(pageKey).push(record);
}}

const stateBeforeWait = await eda.sch_SourceDocument.getPersistState({{ projectId }});
let persistRes = await eda.sch_SourceDocument.waitForPersistReady({{
  projectId,
  timeoutMs: 30000,
}});
if (
  (!persistRes || !persistRes.ok) &&
  persistRes &&
  persistRes.error &&
  persistRes.error.code === 'PERSIST_TIMEOUT'
) {{
  persistRes = await eda.sch_SourceDocument.waitForPersistReady({{
    projectId,
    timeoutMs: 90000,
  }});
}}
if (!persistRes || !persistRes.ok) {{
  const code = persistRes && persistRes.error ? persistRes.error.code : 'UNKNOWN';
  const msg = persistRes && persistRes.error ? persistRes.error.message : 'waitForPersistReady failed';
  throw new Error(`PERSIST_ERROR [${{code}}]: ${{msg}}`);
}}

// Apply highlight colors per page via canvas modify + save (preserves Source schema validity)
const styledPages = [];
if (addedByPage.size > 0) {{
  await sleep(800);
}}
for (const [pageKey, pageItems] of addedByPage.entries()) {{
  const pageUuid = pageUuidByKey.get(pageKey);
  let tabId = await eda.dmt_EditorControl.openDocument(pageUuid);
  if (!tabId || !(await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000))) {{
    throw new Error(`DOC_OPEN_FAILED: unable to ready document ${{pageKey}} (${{pageUuid}})`);
  }}
  await eda.dmt_EditorControl.activateDocument(tabId);
  await sleep(250);
  const expectedIds = pageItems.map((rec) => rec.primitiveId);
  let allPresent = false;
  for (let syncTry = 0; syncTry < 10; syncTry += 1) {{
    if (eda.sch_Document && eda.sch_Document.waitForAllDocsConsistent) {{
      await eda.sch_Document.waitForAllDocsConsistent({{ timeoutMs: 15000 }});
    }}
    const presentSet = new Set(
      (await eda.sch_PrimitiveText.getAll()).map((t) => t.getState_PrimitiveId())
    );
    if (expectedIds.every((id) => presentSet.has(id))) {{
      allPresent = true;
      break;
    }}
    if (syncTry === 3 || syncTry === 7) {{
      await eda.dmt_EditorControl.closeDocument(tabId);
      await sleep(400);
      tabId = await eda.dmt_EditorControl.openDocument(pageUuid);
      if (!tabId || !(await eda.dmt_EditorControl.waitForDocumentReady(tabId, 30000))) {{
        throw new Error(`DOC_REOPEN_FAILED: unable to ready document ${{pageKey}} (${{pageUuid}})`);
      }}
      await eda.dmt_EditorControl.activateDocument(tabId);
    }}
    await sleep(350);
  }}
  if (!allPresent) {{
    const visibleIds = (await eda.sch_PrimitiveText.getAll()).map((t) =>
      t.getState_PrimitiveId()
    );
    throw new Error(
      `SYNC_MISSING_PRIMITIVES on ${{pageKey}}: expected=${{expectedIds.join(',')}} visible=${{visibleIds.join(',')}}`
    );
  }}
  for (const rec of pageItems) {{
    if (!rec.color) continue;
    let mod = null;
    for (let attempt = 0; attempt < 10; attempt += 1) {{
      const curDoc =
        eda.dmt_SelectControl && eda.dmt_SelectControl.getCurrentDocumentInfo
          ? await eda.dmt_SelectControl.getCurrentDocumentInfo()
          : null;
      if (!curDoc || curDoc.uuid !== pageUuid) {{
        await eda.dmt_EditorControl.activateDocument(tabId);
        await sleep(250);
      }}
      mod = await eda.sch_PrimitiveText.modify(rec.primitiveId, {{ textColor: rec.color }});
      if (mod) break;
      await sleep(300);
    }}
    if (!mod) {{
      const curDoc =
        eda.dmt_SelectControl && eda.dmt_SelectControl.getCurrentDocumentInfo
          ? await eda.dmt_SelectControl.getCurrentDocumentInfo()
          : null;
      const visibleIds = (await eda.sch_PrimitiveText.getAll()).map((t) =>
        t.getState_PrimitiveId()
      );
      throw new Error(
        `COLOR_MODIFY_FAILED: ${{rec.primitiveId}} on ${{pageKey}} (curDoc=${{curDoc && curDoc.uuid}}, visible=${{visibleIds.join(',')}})`
      );
    }}
  }}
  const saved = await eda.sch_Document.save();
  if (!saved) {{
    throw new Error(`DOC_SAVE_FAILED: ${{pageKey}}`);
  }}
  await eda.sch_SourceDocument.waitForPersistReady({{ projectId, timeoutMs: 30000 }});
  await sleep(400);
  if (PLAN.closeTabs) {{
    await eda.dmt_EditorControl.closeDocument(tabId);
    await sleep(200);
  }}
  styledPages.push({{ pageKey, count: pageItems.length, saved }});
}}
if (styledPages.length > 0) {{
  await eda.sch_SourceDocument.waitForPersistReady({{ projectId, timeoutMs: 30000 }});
  await sleep(600);
}}

const stateAfterWait = await eda.sch_SourceDocument.getPersistState({{ projectId }});

return {{
  projectId,
  removedCount: removed.length,
  addedCount: added.length,
  removed,
  added,
  styledPages,
  persistBefore: stateBeforeWait && stateBeforeWait.ok ? stateBeforeWait.value : stateBeforeWait,
  persistResult: persistRes.value,
  persistAfter: stateAfterWait && stateAfterWait.ok ? stateAfterWait.value : stateAfterWait,
}};
"""


def _sanitize_slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip())
    return cleaned.strip("_") or "project"


def _sidecar_dir(report_path: Path | None) -> Path:
    if report_path is not None:
        return (report_path.parent / ".boardlink_writeback").resolve()
    return (Path(tempfile.gettempdir()) / "boardlink_writeback").resolve()


def _resolve_clean_only_projects(project_path: str | Path) -> dict[Path, Path]:
    s_root, s_manifest = _resolve_project_paths(project_path)
    return {s_root: s_manifest}


def execute_writeback(
    *,
    report_path: str | Path | None = None,
    mating_path: str | Path | None = None,
    project_path: str | Path | None = None,
    out_project: str | Path | None = None,
    dry_run: bool = False,
    clean: bool = False,
    side: str = "both",
    headless: bool = True,
    cli_executable: str | None = None,
    timeout_sec: int = 120,
    bridge: EdaCliBridge | None = None,
) -> dict[str, Any]:
    """Execute gated, in-place (default) or Copy-on-Write, colored schematic writeback."""
    if report_path is None and not clean:
        raise ValueError("必须提供 --report（除非仅执行 --clean 清理模式）。")
    if bool(mating_path) == bool(project_path):
        raise ValueError("必须且只能提供 --mating 或 --project 之一。")
    if side not in ("both", "a", "b"):
        raise ValueError(f"不支持的 --side 取值: {side!r}（仅支持 both / a / b）")

    in_place = out_project is None
    r_path = Path(report_path).resolve() if report_path is not None else None
    if r_path is not None:
        if not r_path.is_file():
            raise FileNotFoundError(f"未找到审查报告文件: {r_path}")
        report_data = json.loads(r_path.read_text(encoding="utf-8"))
        if not isinstance(report_data, dict):
            raise ValueError(f"审查报告顶层必须为 JSON 对象: {r_path}")
        eligible_findings, gating = filter_writeback_findings(report_data)
    else:
        eligible_findings = []
        gating = {
            "total_findings": 0,
            "eligible_count": 0,
            "skipped_count": 0,
            "skipped_by_verdict": {},
            "skipped_finding_ids": [],
        }

    mating_cfg: MatingConfig | None = None
    if mating_path is not None:
        mating_cfg = load_mating_config(mating_path)
    elif eligible_findings:
        assert project_path is not None
        mating_cfg = discover_mating_config(project_path)
        if not mating_cfg.entries and mating_cfg.ambiguities:
            raise ValueError(
                "工程存在多组同规格接插件候选歧义，无法自动定位标注锚点，请改用 --mating 显式指定。"
            )

    source_projects: dict[Path, Path] = {}
    if mating_cfg is not None:
        for entry in mating_cfg.entries:
            for p in (entry.board_a, entry.board_b):
                s_root, s_manifest = _resolve_project_paths(p)
                source_projects[s_root] = s_manifest
    else:
        assert project_path is not None
        source_projects = _resolve_clean_only_projects(project_path)

    artifact_dir = Path(out_project).resolve() if out_project is not None else _sidecar_dir(r_path)
    multi_project = len(source_projects) > 1
    project_plans: dict[Path, WritebackProjectPlan] = {}

    for s_root, s_manifest in sorted(source_projects.items()):
        suffix = f"_{_sanitize_slug(s_manifest.stem)}" if multi_project else ""
        manifest_json_path = artifact_dir / f"boardlink_writeback_manifest{suffix}.json"
        script_js_path = artifact_dir / f"boardlink_writeback_script{suffix}.js"

        if in_place:
            _validate_inplace_target(s_root)
            copy_root = s_root
            copy_manifest = s_manifest
        else:
            out_dir = Path(out_project).resolve()
            target_copy_dir = (
                out_dir / _sanitize_slug(s_manifest.stem) if multi_project else out_dir
            )
            _validate_copy_target(s_root, target_copy_dir)
            if dry_run:
                existing_copy_manifests = (
                    sorted(target_copy_dir.glob("*.eprj3")) if target_copy_dir.is_dir() else []
                )
                copy_root = target_copy_dir
                copy_manifest = (
                    existing_copy_manifests[0]
                    if existing_copy_manifests
                    else target_copy_dir / s_manifest.name
                )
            else:
                copy_root, copy_manifest = prepare_project_copy(s_root, target_copy_dir)

        project_plans[s_root] = WritebackProjectPlan(
            source_root=s_root,
            source_manifest=s_manifest,
            copy_root=copy_root,
            copy_manifest=copy_manifest,
            manifest_json_path=manifest_json_path,
            script_js_path=script_js_path,
            in_place=in_place,
        )

    pages_by_source: dict[Path, list[TargetPageInfo]] = {}
    for s_root, plan in project_plans.items():
        if in_place:
            inspect_root = s_root
            inspect_manifest = plan.source_manifest
        elif dry_run:
            existing_copy_manifests = (
                sorted(plan.copy_root.glob("*.eprj3")) if plan.copy_root.is_dir() else []
            )
            inspect_root = plan.copy_root if existing_copy_manifests else s_root
            inspect_manifest = (
                existing_copy_manifests[0] if existing_copy_manifests else plan.source_manifest
            )
        else:
            inspect_root = plan.copy_root
            inspect_manifest = plan.copy_manifest
        pages_by_source[s_root] = _discover_project_pages(inspect_root, inspect_manifest)

    # 1. Plan removals for existing `[BoardLink]` annotations (idempotent across all pages in project)
    for s_root, plan in project_plans.items():
        for page in pages_by_source[s_root]:
            for prim_id, text_val in page.existing_boardlink_texts:
                plan.removals.append(
                    WritebackRemoval(
                        schematic_name=page.schematic_name,
                        page_name=page.page_name,
                        esch2_path=to_posix_path(page.esch2_path),
                        primitive_id=prim_id,
                        text=text_val,
                    )
                )

    # 2. Plan additions grouped per schematic page so all annotations sit cleanly below the full circuit
    if eligible_findings:
        assert mating_cfg is not None
        entries_by_conn = {entry.spec.connection_id: entry for entry in mating_cfg.entries}
        grouped_pages: dict[
            tuple[Path, str, str],
            tuple[TargetPageInfo, list[tuple[dict[str, Any], str, str]]],
        ] = {}
        seen_anchor_finding: set[tuple[Path, str, str, str, str]] = set()

        for finding in eligible_findings:
            conn_id = str(finding.get("connection_id") or "").strip()
            entry = entries_by_conn.get(conn_id)
            if entry is None:
                if len(mating_cfg.entries) == 1:
                    entry = mating_cfg.entries[0]
                else:
                    raise KeyError(f"mating 配置中未找到 connection_id={conn_id!r}")

            sides_to_apply: list[tuple[Path, str | None, str]] = []
            if side in ("both", "a"):
                s_root_a, _ = _resolve_project_paths(entry.board_a)
                sides_to_apply.append((s_root_a, entry.board_a_name, entry.spec.board_a_ref))
            if side in ("both", "b"):
                s_root_b, _ = _resolve_project_paths(entry.board_b)
                sides_to_apply.append((s_root_b, entry.board_b_name, entry.spec.board_b_ref))

            fid = str(finding.get("id") or "").strip()
            for s_root, board_name, refdes in sides_to_apply:
                page = _find_target_page(
                    pages_by_source[s_root],
                    board_name=board_name,
                    refdes=refdes,
                )
                dedup_key = (
                    s_root,
                    page.schematic_name,
                    page.page_name,
                    refdes,
                    fid or _format_annotation_text(finding),
                )
                if dedup_key in seen_anchor_finding:
                    continue
                seen_anchor_finding.add(dedup_key)

                page_grp_key = (s_root, page.schematic_name, page.page_name)
                if page_grp_key not in grouped_pages:
                    grouped_pages[page_grp_key] = (page, [])
                grouped_pages[page_grp_key][1].append(
                    (finding, board_name or page.board_title or "", refdes)
                )

        for (s_root, _sch, _pg), (page, items_list) in grouped_pages.items():
            fallback_ref = items_list[0][2]
            fallback_anchor = page.connectors[fallback_ref]
            coords = _layout_annotations_for_page(
                circuit_bbox=page.circuit_bbox,
                title_block_top_y=page.title_block_top_y,
                fallback_anchor=fallback_anchor,
                count=len(items_list),
            )
            plan = project_plans[s_root]
            for (finding, board_label, refdes), (ax, ay) in zip(items_list, coords):
                severity = str(finding.get("severity") or "").upper()
                plan.additions.append(
                    WritebackAddition(
                        finding_id=str(finding.get("id") or ""),
                        verdict=str(finding.get("verdict") or "").upper(),
                        severity=severity,
                        connection_id=str(finding.get("connection_id") or ""),
                        board_name=board_label,
                        refdes=refdes,
                        schematic_name=page.schematic_name,
                        page_name=page.page_name,
                        esch2_path=to_posix_path(page.esch2_path),
                        text=_format_annotation_text(finding),
                        x=ax,
                        y=ay,
                        rotation=0.0,
                        color=color_for_severity(severity),
                    )
                )

    for plan in project_plans.values():
        touched: set[Path] = set()
        for r in plan.removals:
            touched.add(Path(r.esch2_path))
        for a in plan.additions:
            touched.add(Path(a.esch2_path))
        plan.modified_esch2_files = sorted(touched)

    artifact_dir.mkdir(parents=True, exist_ok=True)
    generated_manifests: list[str] = []
    generated_scripts: list[str] = []

    for plan in project_plans.values():
        manifest_payload = {
            "schema_version": "1.0",
            "dry_run": dry_run,
            "in_place": plan.in_place,
            "clean": clean,
            "side": side,
            "report_path": to_posix_path(r_path) if r_path else None,
            "mating_path": to_posix_path(mating_path) if mating_path else None,
            "project_path": to_posix_path(project_path) if project_path else None,
            "source_project": to_posix_path(plan.source_manifest),
            "target_project": to_posix_path(plan.copy_manifest),
            "gating": gating,
            "removals": [asdict(r) for r in plan.removals],
            "additions": [asdict(a) for a in plan.additions],
        }
        plan.manifest_json_path.write_text(
            json.dumps(manifest_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        js_code = render_writeback_js(plan.removals, plan.additions)
        plan.script_js_path.write_text(js_code, encoding="utf-8")
        generated_manifests.append(to_posix_path(plan.manifest_json_path))
        generated_scripts.append(to_posix_path(plan.script_js_path))

    total_removed = sum(len(p.removals) for p in project_plans.values())
    total_written = sum(len(p.additions) for p in project_plans.values())
    target_project_label = (
        to_posix_path(next(iter(project_plans.values())).copy_root)
        if in_place and len(project_plans) == 1
        else to_posix_path(artifact_dir)
    )

    if dry_run:
        return {
            "ok": True,
            "mode": "dry_run",
            "write_target_mode": "in_place" if in_place else "copy_on_write",
            "clean": clean,
            "side": side,
            "out_project": target_project_label,
            "gating": gating,
            "annotations_to_remove": total_removed,
            "annotations_to_write": total_written,
            "manifest_files": generated_manifests,
            "script_files": generated_scripts,
            "projects": [
                {
                    "source_project": to_posix_path(p.source_manifest),
                    "target_project": to_posix_path(p.copy_manifest),
                    "target_copy": to_posix_path(p.copy_manifest),
                    "in_place": p.in_place,
                    "removals": [asdict(r) for r in p.removals],
                    "additions": [asdict(a) for a in p.additions],
                }
                for p in project_plans.values()
            ],
            "format_validations": [],
        }

    # Live execution via JLCEDA Pro CLI
    active_bridge = bridge or EdaCliBridge(
        executable=cli_executable,
        default_timeout_sec=timeout_sec,
    )

    project_results: list[dict[str, Any]] = []
    all_validations: list[dict[str, Any]] = []
    overall_ok = True

    for plan in project_plans.values():
        has_ops = bool(plan.removals or plan.additions)
        invoke_result: dict[str, Any] | None = None
        session_id: str | None = None
        session_origin: str | None = None
        reused_user_session = False

        if has_ops:
            active_sess = active_bridge.find_active_project_session(
                plan.copy_manifest, prefer_origin="user"
            )
            if active_sess and str(active_sess.get("origin") or "") == "user":
                # Live desktop user window supports direct WYSIWYG writeback; never close it or its tabs.
                session_id = str(active_sess["sessionId"])
                session_origin = "user"
                reused_user_session = True
                plan.script_js_path.write_text(
                    render_writeback_js(plan.removals, plan.additions, close_tabs=False),
                    encoding="utf-8",
                )
                invoke_env = active_bridge.invoke_code_file(
                    session_id,
                    plan.script_js_path,
                    timeout_ms=max(60000, timeout_sec * 1000),
                )
                invoke_result = invoke_env.get("value")
            else:
                open_info = active_bridge.open_project(
                    plan.copy_manifest,
                    headless=headless,
                    timeout_sec=timeout_sec,
                )
                session_id = str(open_info["sessionId"])
                session_origin = "cli"
                try:
                    invoke_env = active_bridge.invoke_code_file(
                        session_id,
                        plan.script_js_path,
                        timeout_ms=max(60000, timeout_sec * 1000),
                    )
                    invoke_result = invoke_env.get("value")
                finally:
                    active_bridge.close_session(session_id, destroy=True)

        validations: list[dict[str, Any]] = []
        for esch2_file in plan.modified_esch2_files:
            val_res = active_bridge.validate_format(esch2_file)
            validations.append(val_res)
            all_validations.append(val_res)
            if not val_res.get("ok"):
                overall_ok = False

        project_results.append(
            {
                "source_project": to_posix_path(plan.source_manifest),
                "target_project": to_posix_path(plan.copy_manifest),
                "copy_project": to_posix_path(plan.copy_manifest),
                "in_place": plan.in_place,
                "session_id": session_id,
                "session_origin": session_origin,
                "reused_user_session": reused_user_session,
                "executed_cli": has_ops,
                "annotations_removed": len(plan.removals),
                "annotations_written": len(plan.additions),
                "modified_esch2_files": [to_posix_path(f) for f in plan.modified_esch2_files],
                "invoke_result": invoke_result,
                "format_validations": validations,
            }
        )

    return {
        "ok": overall_ok,
        "mode": "live",
        "write_target_mode": "in_place" if in_place else "copy_on_write",
        "clean": clean,
        "side": side,
        "out_project": target_project_label,
        "gating": gating,
        "annotations_removed": total_removed,
        "annotations_written": total_written,
        "manifest_files": generated_manifests,
        "script_files": generated_scripts,
        "projects": project_results,
        "format_validations": all_validations,
    }


__all__ = [
    "ALLOWED_WRITEBACK_VERDICTS",
    "BOARDLINK_TEXT_PREFIX",
    "DEFAULT_ANNOTATION_COLOR",
    "SEVERITY_COLOR_MAP",
    "TargetPageInfo",
    "WritebackAddition",
    "WritebackProjectPlan",
    "WritebackRemoval",
    "color_for_severity",
    "execute_writeback",
    "filter_writeback_findings",
    "prepare_project_copy",
    "render_writeback_js",
]
