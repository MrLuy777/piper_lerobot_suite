"""Unified CLI entry point for piper-suite."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from piper_suite import __version__
from piper_suite.cli.camera_cmd import handle_camera, register_camera_parser
from piper_suite.cli.check_cmd import handle_check, register_check_parser
from piper_suite.cli.data_cmd import handle_data, register_data_parser
from piper_suite.cli.pipeline_cmd import (
    handle_eval_offline,
    handle_infer,
    handle_replay,
    handle_train,
    handle_train_smoke,
    register_pipeline_parsers,
)
from piper_suite.cli.pose_cmd import handle_pose, register_pose_parser
from piper_suite.errors import EXIT_INTERRUPT, EXIT_OK, EXIT_USAGE, exit_code_for


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="piper-suite",
        description="AgileX Piper × LeRobot 全链路套件 CLI",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    register_check_parser(subparsers)
    register_pose_parser(subparsers)
    register_camera_parser(subparsers)
    register_data_parser(subparsers)
    register_pipeline_parsers(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args_list = list(sys.argv[1:] if argv is None else argv)
    try:
        if not args_list:
            parser.print_help()
            return EXIT_OK
        args = parser.parse_args(args_list)
        if args.command == "check":
            return handle_check(args)
        if args.command == "camera":
            return handle_camera(args)
        if args.command == "pose":
            return handle_pose(args)
        if args.command == "data":
            return handle_data(args)
        if args.command == "train":
            return handle_train(args)
        if args.command == "train-smoke":
            return handle_train_smoke(args)
        if args.command == "eval-offline":
            return handle_eval_offline(args)
        if args.command == "replay":
            return handle_replay(args)
        if args.command == "infer":
            return handle_infer(args)
        parser.print_help()
        return EXIT_USAGE
    except SystemExit as exc:
        if exc.code is None:
            return EXIT_OK
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    except BaseException as exc:  # noqa: BLE001
        code = exit_code_for(exc)
        if code == EXIT_INTERRUPT:
            print("\n[中断] 用户中断执行", file=sys.stderr)
        else:
            print(f"[错误] {exc}", file=sys.stderr)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
