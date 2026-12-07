"""Command-line entry point for BoardLink."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys

from boardlink import __version__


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
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return _cmd_doctor()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
