"""Command-line entry point for BoardLink."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys

from boardlink import __version__
from boardlink.parser import parse_eprj3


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
    parsed = parse_eprj3(args.project)
    board = parsed.to_board()
    print(json.dumps(board.to_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    """Deterministically inspect an `.eprj3` project's components, connectors, and nets."""
    board = parse_eprj3(args.project)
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

    p_inspect = sub.add_parser(
        "inspect", help="确定性解析 .eprj3 工程的接插件封装、焊盘坐标、网络与局部子电路"
    )
    p_inspect.add_argument("project", help=".eprj3 工程目录路径或 .eprj3 清单文件路径")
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
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
