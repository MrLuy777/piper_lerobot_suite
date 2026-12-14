"""`piper-suite pose` subcommand handlers."""

from __future__ import annotations

import argparse

from piper_suite.cli.common import confirm_word, resolve_machine_config
from piper_suite.errors import EXIT_OK, EXIT_RUNTIME, ValidationError


def _resolve_target(args: argparse.Namespace) -> tuple[list[float], float] | None:
    from piper_suite.hardware.pose import parse_target_text, target_from_dataset

    if args.target is not None:
        return parse_target_text(args.target)
    if args.from_dataset is not None:
        episodes = None
        if args.episodes:
            episodes = [int(item) for item in args.episodes.split(",") if item.strip()]
        return target_from_dataset(args.from_dataset, episodes)
    return None


def _add_common_pose_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--machine", default=None)
    parser.add_argument("--can", default=None)


def register_pose_parser(subparsers: argparse._SubParsersAction) -> None:
    pose_p = subparsers.add_parser("pose", help="机械臂安全摆位与状态控制")
    pose_sub = pose_p.add_subparsers(dest="pose_cmd", required=True, metavar="<action>")

    show_p = pose_sub.add_parser("show", help="只读查看当前位姿与目标偏差")
    _add_common_pose_args(show_p)
    show_p.add_argument("--target", default=None)
    show_p.add_argument("--from-dataset", default=None)
    show_p.add_argument("--episodes", default=None)
    show_p.add_argument("--tol", type=float, default=15.0)

    goto_p = pose_sub.add_parser("goto", help="单次下发目标并由固件低速插值到位")
    _add_common_pose_args(goto_p)
    goto_p.add_argument("--target", default=None)
    goto_p.add_argument("--from-dataset", default=None)
    goto_p.add_argument("--episodes", default=None)
    goto_p.add_argument("--speed", type=int, default=10)
    goto_p.add_argument("--yes", action="store_true")
    goto_p.add_argument("--dry-run", action="store_true")

    rel_p = pose_sub.add_parser("release", help="失能电机以便手扶摆位")
    _add_common_pose_args(rel_p)
    rel_p.add_argument("--yes", action="store_true")

    hold_p = pose_sub.add_parser("hold", help="以当前实测位姿重新使能并保持")
    _add_common_pose_args(hold_p)
    hold_p.add_argument("--speed", type=int, default=10)
    hold_p.add_argument("--yes", action="store_true")


def handle_pose(args: argparse.Namespace) -> int:
    from piper_suite.hardware.can import PiperConnection
    from piper_suite.hardware.pose import (
        format_pose,
        goto_pose,
        hold_pose,
        release_pose,
        show_pose,
    )

    machine = resolve_machine_config(args.machine, can_override=args.can)
    cmd = args.pose_cmd

    with PiperConnection(machine.can_interface) as conn:
        if cmd == "show":
            target = _resolve_target(args)
            res = show_pose(conn, target=target, tol_deg=args.tol)
            print(f"[当前] {format_pose(res.current_deg, res.current_grip_mm)}")
            if res.target_deg is not None and res.target_grip_mm is not None:
                print(f"[目标] {format_pose(res.target_deg, res.target_grip_mm)}")
                print(f"[偏差] 最大关节偏差 {res.max_delta_deg:.1f}°")
                return EXIT_OK if res.within_tol else EXIT_RUNTIME
            return EXIT_OK

        if cmd == "goto":
            target = _resolve_target(args)
            if target is None:
                raise ValidationError("pose goto 必须提供 --target 或 --from-dataset")
            if not args.dry_run and not confirm_word("GOTO", yes=args.yes):
                print("[取消] 未收到 GOTO")
                return EXIT_RUNTIME
            res = goto_pose(
                conn,
                target[0],
                target[1],
                speed=args.speed,
                dry_run=args.dry_run,
            )
            print(f"[pose goto] {format_pose(res.current_deg, res.current_grip_mm)}")
            return EXIT_OK

        if cmd == "release":
            print("[危险] 失能后臂会塌，先用手托住再继续。")
            if not confirm_word("RELEASE", yes=args.yes):
                print("[取消] 未收到 RELEASE")
                return EXIT_RUNTIME
            release_pose(conn)
            print("[完成] 已失能；摆好后跑 piper-suite pose hold")
            return EXIT_OK

        if cmd == "hold":
            if not confirm_word("HOLD", yes=args.yes):
                print("[取消] 未收到 HOLD")
                return EXIT_RUNTIME
            deg, grip = hold_pose(conn, speed=args.speed)
            print(f"[完成] 已使能并保持：{format_pose(deg, grip)}")
            return EXIT_OK

    raise ValidationError(f"未知 pose 子命令：{cmd}")
