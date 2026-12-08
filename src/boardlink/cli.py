"""Command-line entry point for BoardLink."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys

from pathlib import Path

from boardlink import __version__
from boardlink.geometry import (
    FpcCableType,
    FpcContactSide,
    MatingMode,
    MatingSpec,
    load_mating_config,
    mate_boards,
)
from boardlink.parser import parse_eprj3
from boardlink.rules import check_electrical_mating, check_physical_mating


def _cmd_doctor() -> int:
    """Inspect local runtime and JLCEDA / EasyEDA Pro CLI availability."""
    info = {
        "boardlink_version": __version__,
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "lceda_pro_in_path": shutil.which("lceda-pro"),
        "easyeda_pro_in_path": shutil.which("easyeda-pro"),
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
        if args.mating:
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
                    "mating_file": str(config.source_path),
                    "connection_count": len(conn_payloads),
                    "connections": conn_payloads,
                    "findings": all_findings,
                }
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
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
