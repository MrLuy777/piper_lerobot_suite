"""Unified CLI entry point for piper-suite."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from piper_suite import __version__
from piper_suite.errors import EXIT_OK, UsageError, exit_code_for

SUBCOMMANDS: tuple[tuple[str, str], ...] = (
    ("check", "环境、配置、硬件与数据集全链路诊断"),
    ("pose", "机械臂安全摆位与状态控制"),
    ("data", "只读采集、归档、合并与数据集切分"),
    ("train", "策略训练与训练烟测"),
    ("eval-offline", "离线多维度开环误差评估"),
    ("replay", "数据集动作轨迹回放验证"),
    ("infer", "实机影子与闭环推理"),
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="piper-suite",
        description="AgileX Piper × LeRobot 全链路套件 CLI",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    for name, help_text in SUBCOMMANDS:
        subparsers.add_parser(name, help=help_text, add_help=False)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args_list = list(sys.argv[1:] if argv is None else argv)
    try:
        namespace, _remaining = parser.parse_known_args(args_list)
        if not namespace.command:
            parser.print_help()
            return EXIT_OK
        if args_list in (["-h"], ["--help"]):
            parser.print_help()
            return EXIT_OK
        raise UsageError(
            f"子命令 '{namespace.command}' 尚未完成迁移；请参考 docs/整改待办.md 推进对应模块"
        )
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_OK
    except BaseException as exc:  # noqa: BLE001
        code = exit_code_for(exc)
        if code != 130:
            print(f"[错误] {exc}", file=sys.stderr)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
