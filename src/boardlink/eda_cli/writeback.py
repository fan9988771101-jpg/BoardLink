"""Copy-on-Write schematic annotation writeback engine for JLCEDA Pro (`lceda-pro`).

Safety gates enforced here:
1. Verdict gate: ONLY findings with `verdict` in `{"DETERMINISTIC", "CONFIRMED"}` and
   `allow_writeback != False` are written back. `REVIEW_NEEDED` and `REJECTED` are blocked.
2. Copy-on-Write protection: source `.eprj3` projects (especially under `cases/`) are never
   mutated directly; everything operates on a copy under `--out-project`.
3. Idempotent clean & non-overlapping layout: every annotation carries the `[BoardLink]`
   prefix; re-running or passing `--clean` removes existing `[BoardLink]` `TEXT` primitives
   on the target schematic pages before inserting the new stack, offset cleanly from the
   target connector's symbol bounding box.
4. Persist barrier & format validation: after `SCH_SourcePrimitiveText.add/remove`, the JS
   script awaits `SCH_SourceDocument.waitForPersistReady({ projectId })`, and Python runs
   `lceda-pro format validate --file <modified.esch2>` on every modified schematic file.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from boardlink.eda_cli.bridge import EdaCliBridge, to_posix_path
from boardlink.geometry.spec import load_mating_config
from boardlink.parser.eprj3 import _resolve_project_paths
from boardlink.parser.stream import DocumentBlock, parse_record_stream

BOARDLINK_TEXT_PREFIX = "[BoardLink]"
ALLOWED_WRITEBACK_VERDICTS = frozenset({"DETERMINISTIC", "CONFIRMED"})

_DEFAULT_BBOX = (-20.0, -40.0, 20.0, 40.0)
_LINE_SPACING_UNITS = 20.0  # 20 * 10 mil = 200 mil (5.08 mm) vertical spacing
_CLEARANCE_UNITS = 30.0
_MIN_SAFE_Y_UNITS = 200.0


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
    """New `[BoardLink]` TEXT annotation scheduled near a connector symbol."""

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


@dataclass(frozen=True)
class TargetPageInfo:
    """Resolved schematic page metadata and connector anchors inside one `.eprj3` project."""

    schematic_name: str
    page_name: str
    esch2_path: Path
    board_title: str | None
    connectors: dict[str, tuple[float, float, tuple[float, float, float, float]]]
    existing_boardlink_texts: list[tuple[str, str]]  # [(primitive_id, value), ...]


@dataclass
class WritebackProjectPlan:
    """Writeback execution plan for a single `.eprj3` project copy."""

    source_root: Path
    source_manifest: Path
    copy_root: Path
    copy_manifest: Path
    manifest_json_path: Path
    script_js_path: Path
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
        raise ValueError("审查报告缺少有效的 findings 数组。")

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
    if "cases" in dst.parts:
        raise ValueError(
            f"安全门禁拦截：禁止将写回副本目录置于 cases/ 基准目录下 ({dst})。"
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


def _extract_symbol_bboxes(blocks: list[DocumentBlock]) -> dict[str, tuple[float, float, float, float]]:
    bboxes: dict[str, tuple[float, float, float, float]] = {}
    for blk in blocks:
        if blk.doc_type != "SYMBOL":
            continue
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
    return bboxes


def _scan_esch2_page(
    esch2_path: Path,
    *,
    schematic_name: str,
    page_name: str,
    board_title: str | None,
) -> TargetPageInfo:
    blocks = parse_record_stream(esch2_path)
    symbol_bboxes = _extract_symbol_bboxes(blocks)

    connectors: dict[str, tuple[float, float, tuple[float, float, float, float]]] = {}
    existing_texts: list[tuple[str, str]] = []

    for blk in blocks:
        if blk.doc_type != "SCH_PAGE":
            continue
        attrs_by_parent: dict[str, dict[str, str]] = {}
        for _aid, adata in blk.records_of_type("ATTR"):
            pid = str(adata.get("parentId") or "").strip()
            key = str(adata.get("key") or "").strip()
            if pid and key:
                attrs_by_parent.setdefault(pid, {})[key] = str(adata.get("value") or "").strip()

        for comp_id, cdata in blk.records_of_type("COMPONENT"):
            cattrs = attrs_by_parent.get(comp_id, {})
            refdes = cattrs.get("Designator", "").strip()
            if not refdes or refdes.endswith("?"):
                continue
            try:
                cx = float(cdata.get("x", 0.0))
                cy = float(cdata.get("y", 0.0))
            except (TypeError, ValueError):
                cx, cy = 0.0, 0.0
            sym_uuid = cattrs.get("Symbol", "")
            bbox = symbol_bboxes.get(sym_uuid, _DEFAULT_BBOX)
            connectors[refdes] = (cx, cy, bbox)

        for tid, tdata in blk.records_of_type("TEXT"):
            val = str(tdata.get("value") or "")
            if val.startswith(BOARDLINK_TEXT_PREFIX):
                existing_texts.append((tid, val))

    return TargetPageInfo(
        schematic_name=schematic_name,
        page_name=page_name,
        esch2_path=esch2_path,
        board_title=board_title,
        connectors=connectors,
        existing_boardlink_texts=existing_texts,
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


def _layout_annotations_for_anchor(
    *,
    comp_x: float,
    comp_y: float,
    bbox: tuple[float, float, float, float],
    count: int,
) -> list[tuple[float, float]]:
    """Compute stacked, non-overlapping `(x, y)` coordinates offset from the connector symbol."""
    min_x, min_y, _max_x, max_y = bbox
    anchor_x = round(comp_x + min_x, 2)
    bottom_last_y = comp_y + min_y - _CLEARANCE_UNITS - max(0, count - 1) * _LINE_SPACING_UNITS

    coords: list[tuple[float, float]] = []
    if bottom_last_y >= _MIN_SAFE_Y_UNITS:
        for idx in range(count):
            y = round(comp_y + min_y - _CLEARANCE_UNITS - idx * _LINE_SPACING_UNITS, 2)
            coords.append((anchor_x, y))
    else:
        for idx in range(count):
            y = round(
                comp_y + max_y + _CLEARANCE_UNITS + (count - 1 - idx) * _LINE_SPACING_UNITS,
                2,
            )
            coords.append((anchor_x, y))
    return coords


def render_writeback_js(
    removals: list[WritebackRemoval],
    additions: list[WritebackAddition],
) -> str:
    """Render an async JLCEDA Pro `invoke` JS script using verified Source APIs."""
    plan_payload = {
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

    return f"""// Auto-generated by BoardLink M5 writeback engine.
// Verified against JLCEDA Pro v4.1.126 Source APIs:
// - eda.sch_SourcePrimitiveText.add / remove
// - eda.sch_SourceDocument.getPersistState / waitForPersistReady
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

const validPages = new Set();
for (const sch of schematics || []) {{
  for (const pg of sch.page || []) {{
    validPages.add(`${{sch.name}}::${{pg.name}}`);
  }}
}}

const removed = [];
for (const item of PLAN.removals) {{
  const pageKey = `${{item.schematicName}}::${{item.pageName}}`;
  if (!validPages.has(pageKey)) {{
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
    primitiveId: res.value || item.primitiveId,
  }});
}}

const added = [];
for (const item of PLAN.additions) {{
  const pageKey = `${{item.schematicName}}::${{item.pageName}}`;
  if (!validPages.has(pageKey)) {{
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
  added.push({{
    findingId: item.findingId,
    refdes: item.refdes,
    schematicName: item.schematicName,
    pageName: item.pageName,
    primitiveId: res.value,
    x: item.x,
    y: item.y,
    text: item.text,
  }});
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
const stateAfterWait = await eda.sch_SourceDocument.getPersistState({{ projectId }});

return {{
  projectId,
  removedCount: removed.length,
  addedCount: added.length,
  removed,
  added,
  persistBefore: stateBeforeWait && stateBeforeWait.ok ? stateBeforeWait.value : stateBeforeWait,
  persistResult: persistRes.value,
  persistAfter: stateAfterWait && stateAfterWait.ok ? stateAfterWait.value : stateAfterWait,
}};
"""


def _sanitize_slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip())
    return cleaned.strip("_") or "project"


def execute_writeback(
    *,
    report_path: str | Path | None,
    mating_path: str | Path,
    out_project: str | Path,
    dry_run: bool = False,
    clean: bool = False,
    side: str = "both",
    headless: bool = True,
    cli_executable: str | None = None,
    timeout_sec: int = 120,
    bridge: EdaCliBridge | None = None,
) -> dict[str, Any]:
    """Execute gated, Copy-on-Write, idempotent schematic annotation writeback."""
    if report_path is None and not clean:
        raise ValueError("必须提供 --report（除非仅执行 --clean 清理模式）。")
    if side not in ("both", "a", "b"):
        raise ValueError(f"不支持的 --side 取值: {side!r}（仅支持 both / a / b）")

    mating_cfg = load_mating_config(mating_path)
    out_dir = Path(out_project).resolve()

    if report_path is not None:
        r_path = Path(report_path).resolve()
        if not r_path.is_file():
            raise FileNotFoundError(f"未找到审查报告文件: {r_path}")
        report_data = json.loads(r_path.read_text(encoding="utf-8"))
        if not isinstance(report_data, dict):
            raise ValueError(f"审查报告顶层必须为 JSON 对象: {r_path}")
        eligible_findings, gating = filter_writeback_findings(report_data)
    else:
        r_path = None
        eligible_findings = []
        gating = {
            "total_findings": 0,
            "eligible_count": 0,
            "skipped_count": 0,
            "skipped_by_verdict": {},
            "skipped_finding_ids": [],
        }

    # Group mating entries by unique source project root
    entries_by_conn = {entry.spec.connection_id: entry for entry in mating_cfg.entries}
    source_projects: dict[Path, Path] = {}
    for entry in mating_cfg.entries:
        for p in (entry.board_a, entry.board_b):
            s_root, s_manifest = _resolve_project_paths(p)
            source_projects[s_root] = s_manifest

    multi_project = len(source_projects) > 1
    project_plans: dict[Path, WritebackProjectPlan] = {}

    for s_root, s_manifest in sorted(source_projects.items()):
        target_copy_dir = (
            out_dir / _sanitize_slug(s_manifest.stem) if multi_project else out_dir
        )
        _validate_copy_target(s_root, target_copy_dir)

        if dry_run:
            # Never copy or mutate projects in dry-run; inspect existing copy if present, else source.
            existing_copy_manifests = (
                sorted(target_copy_dir.glob("*.eprj3")) if target_copy_dir.is_dir() else []
            )
            inspect_root = target_copy_dir if existing_copy_manifests else s_root
            inspect_manifest = (
                existing_copy_manifests[0] if existing_copy_manifests else s_manifest
            )
            copy_root = target_copy_dir
            copy_manifest = target_copy_dir / s_manifest.name
        else:
            copy_root, copy_manifest = prepare_project_copy(s_root, target_copy_dir)
            inspect_root, inspect_manifest = copy_root, copy_manifest

        suffix = f"_{_sanitize_slug(s_manifest.stem)}" if multi_project else ""
        manifest_json_path = out_dir / f"boardlink_writeback_manifest{suffix}.json"
        script_js_path = out_dir / f"boardlink_writeback_script{suffix}.js"
        project_plans[s_root] = WritebackProjectPlan(
            source_root=s_root,
            source_manifest=s_manifest,
            copy_root=copy_root,
            copy_manifest=copy_manifest,
            manifest_json_path=manifest_json_path,
            script_js_path=script_js_path,
        )
        # Attach parsed pages temporarily in a separate dict below
        _ = inspect_root, inspect_manifest

    pages_by_source: dict[Path, list[TargetPageInfo]] = {}
    for s_root, plan in project_plans.items():
        if dry_run:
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

    # 2. Plan additions per (source_project, schematic_name, page_name, refdes)
    if eligible_findings:
        grouped_targets: dict[
            tuple[Path, str, str, str, str],
            tuple[TargetPageInfo, list[dict[str, Any]]],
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

                grp_key = (
                    s_root,
                    page.schematic_name,
                    page.page_name,
                    board_name or "",
                    refdes,
                )
                if grp_key not in grouped_targets:
                    grouped_targets[grp_key] = (page, [])
                grouped_targets[grp_key][1].append(finding)

        for (s_root, _sch, _pg, board_label, refdes), (page, findings_list) in grouped_targets.items():
            comp_x, comp_y, bbox = page.connectors[refdes]
            coords = _layout_annotations_for_anchor(
                comp_x=comp_x,
                comp_y=comp_y,
                bbox=bbox,
                count=len(findings_list),
            )
            plan = project_plans[s_root]
            for finding, (ax, ay) in zip(findings_list, coords):
                plan.additions.append(
                    WritebackAddition(
                        finding_id=str(finding.get("id") or ""),
                        verdict=str(finding.get("verdict") or "").upper(),
                        severity=str(finding.get("severity") or "").upper(),
                        connection_id=str(finding.get("connection_id") or ""),
                        board_name=board_label or page.board_title or "",
                        refdes=refdes,
                        schematic_name=page.schematic_name,
                        page_name=page.page_name,
                        esch2_path=to_posix_path(page.esch2_path),
                        text=_format_annotation_text(finding),
                        x=ax,
                        y=ay,
                        rotation=0.0,
                    )
                )

    # Track touched `.esch2` paths (converting source paths to copy paths during dry-run if needed)
    for s_root, plan in project_plans.items():
        touched: set[Path] = set()
        for r in plan.removals:
            touched.add(Path(r.esch2_path))
        for a in plan.additions:
            touched.add(Path(a.esch2_path))
        plan.modified_esch2_files = sorted(touched)

    # Persist dry-run / execution artifacts under `--out-project`
    out_dir.mkdir(parents=True, exist_ok=True)
    generated_manifests: list[str] = []
    generated_scripts: list[str] = []

    for plan in project_plans.values():
        manifest_payload = {
            "schema_version": "1.0",
            "dry_run": dry_run,
            "clean": clean,
            "side": side,
            "report_path": to_posix_path(r_path) if r_path else None,
            "mating_path": to_posix_path(mating_path),
            "source_project": to_posix_path(plan.source_manifest),
            "target_project_copy": to_posix_path(plan.copy_manifest),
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

    if dry_run:
        return {
            "ok": True,
            "mode": "dry_run",
            "clean": clean,
            "side": side,
            "out_project": to_posix_path(out_dir),
            "gating": gating,
            "annotations_to_remove": total_removed,
            "annotations_to_write": total_written,
            "manifest_files": generated_manifests,
            "script_files": generated_scripts,
            "projects": [
                {
                    "source_project": to_posix_path(p.source_manifest),
                    "target_copy": to_posix_path(p.copy_manifest),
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

        if has_ops:
            open_info = active_bridge.open_project(
                plan.copy_manifest,
                headless=headless,
                timeout_sec=timeout_sec,
            )
            session_id = str(open_info["sessionId"])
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
                "copy_project": to_posix_path(plan.copy_manifest),
                "session_id": session_id,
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
        "clean": clean,
        "side": side,
        "out_project": to_posix_path(out_dir),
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
    "TargetPageInfo",
    "WritebackAddition",
    "WritebackProjectPlan",
    "WritebackRemoval",
    "execute_writeback",
    "filter_writeback_findings",
    "prepare_project_copy",
    "render_writeback_js",
]
