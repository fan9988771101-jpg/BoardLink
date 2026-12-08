"""Command-line entry point for BoardLink."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
from pathlib import Path

from boardlink import __version__
from boardlink.adjudicator import (
    adjudicate_reviews,
    load_mate_result,
    render_audit_report_markdown,
)
from boardlink.context import enrich_pin_pairs_context
from boardlink.eda_cli import EdaCliError, execute_writeback
from boardlink.geometry import (
    FpcCableType,
    FpcContactSide,
    MatingMode,
    MatingSpec,
    discover_mating_config,
    load_mating_config,
    mate_boards,
)
from boardlink.parser import parse_eprj3
from boardlink.reviewers.dsh import (
    DEFAULT_REVIEWER_ID,
    BlindReviewError,
    ReviewerNotConfiguredError,
    probe_blind_review_backends,
    run_blind_review,
)
from boardlink.reviewers.schema import (
    REVIEWER_OUTPUT_JSON_SCHEMA,
    ReviewerSchemaError,
    load_reviewer_output,
    save_reviewer_output,
)
from boardlink.rules import check_electrical_mating, check_physical_mating


def _cmd_doctor() -> int:
    """Inspect local runtime, JLCEDA CLI, and blind-review backend availability."""
    info = {
        "boardlink_version": __version__,
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "lceda_pro_in_path": shutil.which("lceda-pro"),
        "easyeda_pro_in_path": shutil.which("easyeda-pro"),
        "blind_review": probe_blind_review_backends(),
    }
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def _cmd_dump(args: argparse.Namespace) -> int:
    """Dump all detected connectors (pins, nets, layer, rotation, coordinates) as clean JSON."""
    parsed = parse_eprj3(args.project, board_name=args.board)
    board = parsed.to_board()
    print(json.dumps(board.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    """Deterministically inspect an `.eprj3` project's components, connectors, and nets."""
    board = parse_eprj3(args.project, board_name=args.board)
    if args.ref:
        comp = board.get_component(args.ref)
        seen_pins: set[str] = set()
        pin_contexts = []
        for pad in comp.pads:
            if pad.pin_number in seen_pins:
                continue
            seen_pins.add(pad.pin_number)
            ctx = board.extract_pin_context(comp.refdes, pad.pin_number)
            ctx["x_mm"] = round(pad.x_mm, 4)
            ctx["y_mm"] = round(pad.y_mm, 4)
            pin_contexts.append(ctx)
        payload = {
            "board_name": board.name,
            "refdes": comp.refdes,
            "device_name": comp.device_name,
            "value": comp.value,
            "footprint": comp.footprint,
            "layer": comp.layer.value if comp.layer else None,
            "x_mm": round(comp.x_mm, 4) if comp.x_mm is not None else None,
            "y_mm": round(comp.y_mm, 4) if comp.y_mm is not None else None,
            "rotation_deg": comp.rotation_deg,
            "pitch_mm": comp.pitch_mm,
            "pad_count": len(comp.pads),
            "pins": pin_contexts,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    summary = board.to_summary_dict(connectors_only=args.connectors_only)
    if args.as_json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    print(f"工程名称: {summary['board_name']}")
    print(
        f"器件总数: {summary['component_count']} | 网络总数: {summary['net_count']} | "
        f"展示器件: {len(summary['components'])}"
    )
    for c in summary["components"]:
        tag = "[接插件]" if c["is_connector"] else "[器件]"
        layer = c["layer"] or "N/A"
        pitch = f"{c['pitch_mm']}mm" if c["pitch_mm"] is not None else "-"
        print(
            f"  {tag} {c['refdes']:<6} | {c['device_name'] or '-':<24} | "
            f"封装: {c['footprint'] or '-':<28} | 层: {layer:<6} | "
            f"角度: {c['rotation_deg']} | Pitch: {pitch} | 焊盘: {c['pad_count']}"
        )
    return 0


def _run_mating_entry(
    board_a: object,
    board_b: object,
    spec: MatingSpec,
    *,
    include_context: bool,
) -> tuple[dict[str, object], list[object]]:
    mating = mate_boards(
        board_a,
        board_b,
        spec,
        include_context=include_context,
    )
    findings = check_physical_mating(mating) + check_electrical_mating(mating.pin_pairs)
    entry_payload = mating.to_dict(include_context=include_context)
    entry_payload["findings"] = [f.to_dict() for f in findings]
    return entry_payload, list(findings)


def _cmd_mate(args: argparse.Namespace) -> int:
    """Run deterministic geometric mating and physical/electrical rules on two `.eprj3` boards."""
    try:
        if args.mating and args.project:
            raise ValueError("--mating 与 --project 不能同时传入，请择一使用。")
        if args.mating or args.project:
            if args.project:
                config = discover_mating_config(
                    args.project,
                    pitch_tolerance_mm=(
                        args.pitch_tolerance if args.pitch_tolerance is not None else 0.03
                    ),
                    pad_tolerance_mm=(
                        args.pad_tolerance if args.pad_tolerance is not None else 0.15
                    ),
                )
            else:
                config = load_mating_config(
                    args.mating,
                    board_a_override=args.board_a,
                    board_b_override=args.board_b,
                    board_a_name_override=args.board_a_name,
                    board_b_name_override=args.board_b_name,
                    pitch_tolerance_override=args.pitch_tolerance,
                    pad_tolerance_override=args.pad_tolerance,
                )
            board_cache: dict[tuple[Path, str | None], object] = {}

            def _get_board(path: Path, board_name: str | None) -> object:
                key = (path, board_name)
                if key not in board_cache:
                    board_cache[key] = parse_eprj3(
                        path, board_name=board_name, require_pcb=True
                    )
                return board_cache[key]

            if not config.is_multi and len(config.entries) == 1:
                entry = config.entries[0]
                payload, _ = _run_mating_entry(
                    _get_board(entry.board_a, entry.board_a_name),
                    _get_board(entry.board_b, entry.board_b_name),
                    entry.spec,
                    include_context=args.include_context,
                )
            else:
                conn_payloads: list[dict[str, object]] = []
                all_findings: list[dict[str, object]] = []
                for entry in config.entries:
                    entry_payload, findings = _run_mating_entry(
                        _get_board(entry.board_a, entry.board_a_name),
                        _get_board(entry.board_b, entry.board_b_name),
                        entry.spec,
                        include_context=args.include_context,
                    )
                    conn_payloads.append(entry_payload)
                    all_findings.extend(f.to_dict() for f in findings)
                payload = {
                    "case_name": config.case_name,
                    "mating_file": str(config.source_path) if not config.discovered else None,
                    "project_file": str(config.source_path) if config.discovered else None,
                    "discovered": config.discovered,
                    "connection_count": len(conn_payloads),
                    "connections": conn_payloads,
                    "findings": all_findings,
                }
                if config.discovered:
                    payload["discovery"] = list(config.discovery_notes)
                    payload["ambiguities"] = list(config.ambiguities)
                    payload["needs_user_confirmation"] = bool(config.ambiguities)
        else:
            board_b_path = args.board_b
            if (
                not board_b_path
                and args.board_a
                and args.board_a_name
                and args.board_b_name
            ):
                board_b_path = args.board_a

            missing = [
                flag
                for flag, val in (
                    ("--board-a", args.board_a),
                    ("--ref-a", args.ref_a),
                    ("--board-b", board_b_path),
                    ("--ref-b", args.ref_b),
                    ("--mode", args.mode),
                )
                if not val
            ]
            if missing:
                raise ValueError(
                    f"未使用 --mating 时必须提供以下参数: {', '.join(missing)}"
                )
            board_a = parse_eprj3(
                args.board_a, board_name=args.board_a_name, require_pcb=True
            )
            board_b = parse_eprj3(
                board_b_path, board_name=args.board_b_name, require_pcb=True
            )
            spec = MatingSpec(
                connection_id=args.connection_id or f"{args.ref_a}_{args.ref_b}",
                board_a_ref=args.ref_a,
                board_b_ref=args.ref_b,
                mode=MatingMode(args.mode),
                rotation_offset_deg=args.rotation_offset,
                flip_axis=args.flip_axis,
                anchor_pin_a=args.anchor_pin_a,
                anchor_pin_b=args.anchor_pin_b,
                contact_a=FpcContactSide(args.contact_a) if args.contact_a else None,
                contact_b=FpcContactSide(args.contact_b) if args.contact_b else None,
                cable_type=FpcCableType(args.cable_type) if args.cable_type else None,
                pitch_tolerance_mm=(
                    args.pitch_tolerance if args.pitch_tolerance is not None else 0.03
                ),
                pad_tolerance_mm=(
                    args.pad_tolerance if args.pad_tolerance is not None else 0.15
                ),
                board_a_name=args.board_a_name,
                board_b_name=args.board_b_name,
            )
            payload, _ = _run_mating_entry(
                board_a,
                board_b,
                spec,
                include_context=args.include_context,
            )
    except (ValueError, KeyError, FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


_BLIND_REVIEW_INSTRUCTIONS = (
    "你是一名独立硬件互联盲审工程师。请仅依据提供的物理 Pin-to-Pin 映射与双端局部子电路上下文，"
    "独立审查跨板电气与拓扑隐患，严禁臆测未出现在网表中的器件或电阻。"
    "重点核查 5 大维度：spatial_mirror（镜像/首尾反转）、power_conflict（电源轨碰撞/短路）、"
    "signal_level_dir（信号方向对撞或跨压域直连无电平转换，务必核对双端直连 IC 的 power_rails / supply_voltages_v）、"
    "bus_floating（开漏总线如 I2C 两端均无上拉电阻，务必核对双端 pull_up_resistors 列表，或关键控制脚对端悬空）、"
    "physical_mismatch（Pitch/Pin数/对齐误差）。"
    "正常电源、地或已正确串联限流驱动的引脚（例如含串联限流电阻与 LED 到地）切勿误报。"
    "请严格按照 output_schema 输出纯 JSON，每条 finding 必须引用具体的 connection_id、pin_pairs（如 'H1.5 <-> H2.5'）与真实网表证据。"
)


def _cmd_prepare(args: argparse.Namespace) -> int:
    """Prepare `mate_result.json`, `primary_input.json`, and isolated `blind_input.json`."""
    try:
        if bool(args.mating) == bool(args.project):
            raise ValueError("必须且只能提供 --mating 或 --project 之一。")
        config = (
            discover_mating_config(args.project)
            if args.project
            else load_mating_config(args.mating)
        )
        if not config.entries and config.ambiguities:
            amb_payload = {
                "ok": False,
                "needs_user_confirmation": True,
                "project_file": str(config.source_path),
                "ambiguities": list(config.ambiguities),
                "message": "检测到多组同规格接插件候选歧义，无法自动唯一配对，请询问用户确认或通过 --mating 显式覆盖。",
            }
            print(json.dumps(amb_payload, ensure_ascii=False, indent=2))
            return 2
        board_cache: dict[tuple[Path, str | None], object] = {}

        def _get_board(path: Path, board_name: str | None) -> object:
            key = (path, board_name)
            if key not in board_cache:
                board_cache[key] = parse_eprj3(
                    path, board_name=board_name, require_pcb=True
                )
            return board_cache[key]

        mate_connections: list[dict[str, object]] = []
        enriched_connections: list[dict[str, object]] = []
        blind_connections: list[dict[str, object]] = []
        deterministic_findings: list[dict[str, object]] = []
        total_pin_pairs = 0
        board_a_names: list[str] = []
        board_b_names: list[str] = []

        for entry in config.entries:
            board_a = _get_board(entry.board_a, entry.board_a_name)
            board_b = _get_board(entry.board_b, entry.board_b_name)
            mating = mate_boards(board_a, board_b, entry.spec, include_context=False)
            findings = check_physical_mating(mating) + check_electrical_mating(
                mating.pin_pairs
            )
            finding_dicts = [f.to_dict() for f in findings]
            deterministic_findings.extend(finding_dicts)

            if board_a.name not in board_a_names:
                board_a_names.append(board_a.name)
            if board_b.name not in board_b_names:
                board_b_names.append(board_b.name)

            mate_conn = mating.to_dict(include_context=False)
            mate_conn["findings"] = finding_dicts
            mate_connections.append(mate_conn)

            enriched_pairs = enrich_pin_pairs_context(
                mating.pin_pairs, board_a, board_b, include_legacy_peers=False
            )
            total_pin_pairs += len(enriched_pairs)
            serialized_pairs = [p.to_dict(include_context=True) for p in enriched_pairs]

            enriched_conn = mating.to_dict(include_context=False)
            enriched_conn["pin_pairs"] = serialized_pairs
            enriched_conn["findings"] = finding_dicts
            enriched_connections.append(enriched_conn)

            blind_connections.append(
                {
                    "connection_id": mating.spec.connection_id,
                    "mode": mating.spec.mode.value,
                    "fpc_reversed": mating.fpc_reversed,
                    "max_displacement_mm": round(mating.max_displacement_mm, 4),
                    "board_a": mate_conn["board_a"],
                    "board_b": mate_conn["board_b"],
                    "unmatched_a": mate_conn["unmatched_a"],
                    "unmatched_b": mate_conn["unmatched_b"],
                    "pin_pairs": serialized_pairs,
                }
            )

        board_a_label = " / ".join(board_a_names)
        board_b_label = " / ".join(board_b_names)

        mate_result_payload = {
            "schema_version": "1.0",
            "case_name": config.case_name,
            "mating_file": str(config.source_path) if not config.discovered else None,
            "project_file": str(config.source_path) if config.discovered else None,
            "discovered": config.discovered,
            "board_a": board_a_label,
            "board_b": board_b_label,
            "connection_count": len(mate_connections),
            "connections": mate_connections,
            "findings": deterministic_findings,
        }
        if config.discovered:
            mate_result_payload["discovery"] = list(config.discovery_notes)
            mate_result_payload["ambiguities"] = list(config.ambiguities)
            mate_result_payload["needs_user_confirmation"] = bool(config.ambiguities)

        primary_input_payload = {
            "schema_version": "1.0",
            "packet_type": "primary_review_input",
            "case_name": config.case_name,
            "discovered": config.discovered,
            "board_a": board_a_label,
            "board_b": board_b_label,
            "review_instructions": _BLIND_REVIEW_INSTRUCTIONS,
            "mate_result": mate_result_payload,
            "connections": enriched_connections,
            "deterministic_findings": deterministic_findings,
            "output_schema": REVIEWER_OUTPUT_JSON_SCHEMA,
        }
        if config.discovered:
            primary_input_payload["discovery"] = list(config.discovery_notes)
            primary_input_payload["ambiguities"] = list(config.ambiguities)
            primary_input_payload["needs_user_confirmation"] = bool(config.ambiguities)

        blind_input_payload = {
            "schema_version": "1.0",
            "packet_type": "blind_review_input",
            "packet_id": "blind_audit_packet",
            "review_instructions": _BLIND_REVIEW_INSTRUCTIONS,
            "connection_count": len(blind_connections),
            "connections": blind_connections,
            "output_schema": REVIEWER_OUTPUT_JSON_SCHEMA,
        }

        out_dir = Path(args.out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        mate_path = out_dir / "mate_result.json"
        primary_path = out_dir / "primary_input.json"
        blind_path = out_dir / "blind_input.json"

        mate_path.write_text(
            json.dumps(mate_result_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        primary_path.write_text(
            json.dumps(primary_input_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        blind_path.write_text(
            json.dumps(blind_input_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except (ValueError, KeyError, FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    summary = {
        "out_dir": str(out_dir),
        "mate_result": str(mate_path),
        "primary_input": str(primary_path),
        "blind_input": str(blind_path),
        "discovered": config.discovered,
        "connection_count": len(mate_connections),
        "pin_pair_count": total_pin_pairs,
        "deterministic_finding_count": len(deterministic_findings),
    }
    if config.discovered:
        summary["discovery"] = list(config.discovery_notes)
        summary["ambiguities"] = list(config.ambiguities)
        summary["needs_user_confirmation"] = bool(config.ambiguities)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _cmd_adjudicate(args: argparse.Namespace) -> int:
    """Adjudicate deterministic findings and 0..N reviewer outputs into `AuditReport`."""
    try:
        mate_data = load_mate_result(args.mate)
        reviews = [load_reviewer_output(p) for p in (args.review or [])]
        report = adjudicate_reviews(mate_data, reviews)

        out_json = Path(args.out_json).resolve()
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        out_md_path: Path | None = None
        if args.out_md:
            out_md_path = Path(args.out_md).resolve()
            out_md_path.parent.mkdir(parents=True, exist_ok=True)
            out_md_path.write_text(
                render_audit_report_markdown(report),
                encoding="utf-8",
            )
    except (
        ReviewerSchemaError,
        ValueError,
        KeyError,
        FileNotFoundError,
        json.JSONDecodeError,
        OSError,
    ) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    summary = {
        "case_name": report.case_name,
        "out_json": str(out_json),
        "out_md": str(out_md_path) if out_md_path else None,
        "adjudication_mode": report.metadata.get("adjudication_mode"),
        "reviewer_count": report.metadata.get("reviewer_count", 0),
        "finding_count": len(report.findings),
        "confirmed_count": report.confirmed_count,
        "verdict_summary": report.metadata.get("verdict_summary", {}),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _cmd_review(args: argparse.Namespace) -> int:
    """Run automated non-interactive blind review against `blind_input.json`."""
    try:
        in_path = Path(args.input).resolve()
        if not in_path.is_file():
            raise FileNotFoundError(f"未找到盲审输入包文件: {in_path}")
        blind_packet = json.loads(in_path.read_text(encoding="utf-8"))
        if not isinstance(blind_packet, dict):
            raise ValueError("盲审输入包顶层必须为 JSON 对象。")  # noqa: TRY004

        output, used_backend = run_blind_review(
            blind_packet,
            input_path=in_path,
            backend=args.backend,
            reviewer_id=args.reviewer_id,
            model=args.model,
            base_url=args.base_url,
            api_key_env=args.api_key_env,
            dsh_cmd=args.dsh_cmd,
            env_file=args.env_file,
            timeout_sec=args.timeout,
        )
        out_path = save_reviewer_output(output, args.out)
    except (
        ReviewerNotConfiguredError,
        BlindReviewError,
        ReviewerSchemaError,
        ValueError,
        FileNotFoundError,
        json.JSONDecodeError,
        OSError,
    ) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    summary = {
        "out": str(out_path),
        "backend": used_backend,
        "reviewer_id": output.reviewer_id,
        "model": output.model,
        "finding_count": len(output.findings),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _cmd_writeback(args: argparse.Namespace) -> int:
    """Write gated (`DETERMINISTIC` / `CONFIRMED`) findings back to a `.eprj3` schematic."""
    try:
        if not args.report and not args.clean:
            raise ValueError("必须提供 --report 审查报告路径（或仅传入 --clean 执行清理）。")
        if bool(args.mating) == bool(args.project):
            raise ValueError("必须且只能提供 --mating 或 --project 之一。")
        headless = str(args.headless).lower() != "false"
        result = execute_writeback(
            report_path=args.report,
            mating_path=args.mating,
            project_path=args.project,
            out_project=args.out_project,
            dry_run=bool(args.dry_run),
            clean=bool(args.clean),
            side=args.side,
            headless=headless,
            cli_executable=args.cli_exe,
            timeout_sec=int(args.timeout),
        )
    except (
        EdaCliError,
        ValueError,
        KeyError,
        FileNotFoundError,
        json.JSONDecodeError,
        OSError,
    ) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="boardlink",
        description="BoardLink — 跨 .eprj3 多板系统级互联防呆审查 Agent CLI",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"boardlink {__version__}",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("doctor", help="检查本地 Python 与嘉立创 EDA CLI 环境状态")

    p_dump = sub.add_parser(
        "dump", help="输出 .eprj3 工程所有接插件及其引脚、网络名、层别和坐标的纯净 JSON"
    )
    p_dump.add_argument("project", help=".eprj3 工程目录路径或 .eprj3 清单文件路径")
    p_dump.add_argument("--board", help="可选：单工程多板模式下指定要抽取的子板名")

    p_inspect = sub.add_parser(
        "inspect", help="确定性解析 .eprj3 工程的接插件封装、焊盘坐标、网络与局部子电路"
    )
    p_inspect.add_argument("project", help=".eprj3 工程目录路径或 .eprj3 清单文件路径")
    p_inspect.add_argument("--board", help="可选：单工程多板模式下指定要抽取的子板名")
    p_inspect.add_argument("--ref", help="查看指定位号（如 J1）的引脚网络与对端局部子电路上下文")
    p_inspect.add_argument(
        "--connectors-only",
        action="store_true",
        help="仅展示识别到的接插件器件",
    )
    p_inspect.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="以 JSON 格式输出完整解析结果",
    )

    p_mate = sub.add_parser(
        "mate", help="执行双板接插件 3D 刚体/FPC 确定性几何映射与物理/电气防呆预检"
    )
    p_mate.add_argument(
        "--mating",
        help="mating.json 配置文件路径（支持单个或多个连接定义，可与 --board-a/--board-b 覆盖联用）",
    )
    p_mate.add_argument(
        "--project",
        help="单工程多板 .eprj3 目录或清单路径（省略 --mating，自动扫描接插件并推断对接关系）",
    )
    p_mate.add_argument("--board-a", help="Board A 的 .eprj3 工程目录或清单路径")
    p_mate.add_argument("--board-a-name", help="可选：单工程多板模式下 Board A 的子板名")
    p_mate.add_argument("--ref-a", help="Board A 目标接插件位号（如 J1）")
    p_mate.add_argument("--board-b", help="Board B 的 .eprj3 工程目录或清单路径（单工程多板且已传 --board-a-name/--board-b-name 时可省略）")
    p_mate.add_argument("--board-b-name", help="可选：单工程多板模式下 Board B 的子板名")
    p_mate.add_argument("--ref-b", help="Board B 目标接插件位号（如 J2）")
    p_mate.add_argument(
        "--mode",
        choices=[m.value for m in MatingMode],
        help="物理对接模式",
    )
    p_mate.add_argument("--connection-id", help="连接关系 ID（默认 <ref_a>_<ref_b>）")
    p_mate.add_argument(
        "--rotation-offset",
        type=float,
        default=0.0,
        help="板对板平面相对旋转角（度，逆时针为正，默认 0.0）",
    )
    p_mate.add_argument(
        "--flip-axis",
        choices=["y", "x"],
        default="y",
        help="b2b_face_to_face 翻面轴：y 表示 x->-x（默认），x 表示 y->-y",
    )
    p_mate.add_argument("--anchor-pin-a", help="可选：Board A 锚点引脚号")
    p_mate.add_argument("--anchor-pin-b", help="可选：Board B 锚点引脚号")
    p_mate.add_argument(
        "--contact-a",
        choices=[c.value for c in FpcContactSide],
        help="FPC 模式：Board A 座子接触面",
    )
    p_mate.add_argument(
        "--contact-b",
        choices=[c.value for c in FpcContactSide],
        help="FPC 模式：Board B 座子接触面",
    )
    p_mate.add_argument(
        "--cable-type",
        choices=[t.value for t in FpcCableType],
        help="FPC 模式：排线类型",
    )
    p_mate.add_argument(
        "--pitch-tolerance",
        type=float,
        default=None,
        help="Pitch 物理匹配容差（mm，默认 0.03）",
    )
    p_mate.add_argument(
        "--pad-tolerance",
        type=float,
        default=None,
        help="刚体对齐焊盘距离容差（mm，默认 0.15）",
    )
    p_mate.add_argument(
        "--include-context",
        action="store_true",
        help="在输出的 pin_pairs 中附带双端局部子电路上下文",
    )

    p_prepare = sub.add_parser(
        "prepare",
        help="执行确定性映射与局部子电路提取，生成 mate_result.json / primary_input.json / 隔离盲审包 blind_input.json",
    )
    p_prepare.add_argument(
        "--mating",
        default=None,
        help="mating.json 配置文件路径（与 --project 二选一）",
    )
    p_prepare.add_argument(
        "--project",
        default=None,
        help="单工程多板 .eprj3 目录或清单路径（免手写 mating.json，自动发现接插件配对）",
    )
    p_prepare.add_argument(
        "--out-dir",
        required=True,
        help="输出目录路径（自动创建）",
    )

    p_adj = sub.add_parser(
        "adjudicate",
        help="汇总确定性规则与多份独立盲审报告，执行多数决裁决并生成 JSON/Markdown 报告",
    )
    p_adj.add_argument(
        "--mate",
        required=True,
        help="mate_result.json 或 boardlink mate 输出 JSON 路径",
    )
    p_adj.add_argument(
        "--review",
        action="append",
        default=[],
        help="审委输出 JSON 路径（可重复传入 0、1、2、3+ 份）",
    )
    p_adj.add_argument(
        "--out-json",
        required=True,
        help="裁决后 AuditReport JSON 输出路径",
    )
    p_adj.add_argument(
        "--out-md",
        help="可选：人类可读 Markdown 审查报告输出路径",
    )

    p_rev = sub.add_parser(
        "review",
        help="非交互式调用本地 DSH CLI 或 OpenAI 兼容 API（如 DeepSeek）对 blind_input.json 执行自动盲审",
    )
    p_rev.add_argument(
        "--input",
        required=True,
        help="隔离盲审包 blind_input.json 路径",
    )
    p_rev.add_argument(
        "--out",
        required=True,
        help="标准审委输出 JSON 路径（如 review_deepseek.json）",
    )
    p_rev.add_argument(
        "--backend",
        choices=["auto", "dsh", "api"],
        default="auto",
        help="盲审调用后端：auto（优先 DSH CLI，次选 API）/ dsh / api（默认 auto）",
    )
    p_rev.add_argument(
        "--reviewer-id",
        default=DEFAULT_REVIEWER_ID,
        help=f"审委标识（默认 {DEFAULT_REVIEWER_ID}）",
    )
    p_rev.add_argument(
        "--model",
        help="覆盖模型名（默认读取 DEEPSEEK_MODEL 或 deepseek-chat）",
    )
    p_rev.add_argument(
        "--base-url",
        help="OpenAI 兼容 API Base URL（默认读取 DEEPSEEK_BASE_URL 或 https://api.deepseek.com/v1）",
    )
    p_rev.add_argument(
        "--api-key-env",
        default="DEEPSEEK_API_KEY",
        help="读取 API Key 的环境变量名（默认 DEEPSEEK_API_KEY）",
    )
    p_rev.add_argument(
        "--dsh-cmd",
        help="自定义 DSH CLI 命令模板（支持 {prompt_file} / {input_file} / {output_file} / {model}）",
    )
    p_rev.add_argument(
        "--env-file",
        help="可选：.env 文件路径（默认自动探测当前目录 .env）",
    )
    p_rev.add_argument(
        "--timeout",
        type=int,
        default=180,
        help="单次调用超时秒数（默认 180）",
    )

    p_wb = sub.add_parser(
        "writeback",
        help="通过 lceda-pro CLI 将已确认（DETERMINISTIC/CONFIRMED）缺陷写回 .eprj3 原理图（默认原地写回）并做格式校验",
    )
    p_wb.add_argument(
        "--report",
        default=None,
        help="裁决报告 audit_report.json 路径（仅传 --clean 时可省略）",
    )
    p_wb.add_argument(
        "--mating",
        default=None,
        help="mating.json 配置文件路径（与 --project 二选一）",
    )
    p_wb.add_argument(
        "--project",
        default=None,
        help="单工程多板 .eprj3 目录或清单路径（免手写 mating.json；支持 --clean 一键清理）",
    )
    p_wb.add_argument(
        "--out-project",
        default=None,
        help="可选：Copy-on-Write 目标副本输出目录（省略时默认原地写回原工程；严禁对 cases/ 目录原地写回）",
    )
    p_wb.add_argument(
        "--dry-run",
        action="store_true",
        help="无头预演模式：不启动 lceda-pro，仅生成目标写回清单 JSON 与 JS 脚本",
    )
    p_wb.add_argument(
        "--clean",
        action="store_true",
        help="清理同一原理图上已有的 [BoardLink] 旧标注（可单独使用或与 --report 联用）",
    )
    p_wb.add_argument(
        "--side",
        choices=["both", "a", "b"],
        default="both",
        help="标注写回目标板侧：both（默认双侧）/ a / b",
    )
    p_wb.add_argument(
        "--headless",
        choices=["true", "false"],
        default="true",
        help="lceda-pro open 是否使用无头渲染窗口（默认 true）",
    )
    p_wb.add_argument(
        "--cli-exe",
        default=None,
        help="可选：显式指定 lceda-pro / easyeda-pro 可执行文件路径",
    )
    p_wb.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="CLI 调用超时秒数（默认 120）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return _cmd_doctor()
    if args.command == "dump":
        return _cmd_dump(args)
    if args.command == "inspect":
        return _cmd_inspect(args)
    if args.command == "mate":
        return _cmd_mate(args)
    if args.command == "prepare":
        return _cmd_prepare(args)
    if args.command == "adjudicate":
        return _cmd_adjudicate(args)
    if args.command == "review":
        return _cmd_review(args)
    if args.command == "writeback":
        return _cmd_writeback(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
