"""`piper-suite data` subcommand handlers."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from piper_suite.cli.common import add_machine_options, resolve_machine_config
from piper_suite.errors import EXIT_OK, EXIT_VALIDATION, ValidationError
from piper_suite.specs import VALID_GOAL_REGIONS


def _parse_goals(args: argparse.Namespace, episodes: int) -> list[str]:
    if args.goal_sequence:
        goals = [item.strip() for item in args.goal_sequence.split(",") if item.strip()]
    elif args.goal_region:
        goals = [args.goal_region.strip()] * episodes
    else:
        raise ValidationError("必须指定 --goal-region 或 --goal-sequence")
    bad = [g for g in goals if g not in VALID_GOAL_REGIONS]
    if bad:
        raise ValidationError(f"goal_region 只能是 {sorted(VALID_GOAL_REGIONS)}，当前含 {bad}")
    if len(goals) != episodes:
        raise ValidationError(f"goal_sequence 长度为 {len(goals)}，但 --episodes 为 {episodes}")
    return goals


def _run_data_record(args: argparse.Namespace) -> int:
    from piper_suite.data.collect import record_session, resolve_data_task_name

    machine = resolve_machine_config(
        args.machine,
        can_override=args.can,
        ext_camera_override=args.external_camera,
        wri_camera_override=args.wrist_camera,
        width_override=args.width,
        height_override=args.height,
        camera_fps_override=args.camera_fps,
        captures_dir_override=args.captures_dir,
    )
    fps = args.fps or machine.default_fps
    episodes = args.episodes or machine.default_episodes
    episode_seconds = args.episode_seconds or machine.default_episode_seconds
    goals = _parse_goals(args, episodes)
    cleaned_task = str(args.task).strip()
    data_task_name = resolve_data_task_name(cleaned_task, args.data_task_name)

    stamp = time.strftime("%Y%m%d_%H%M")
    root = (
        Path(args.root).expanduser().resolve()
        if args.root
        else machine.captures_dir / f"{stamp}_{data_task_name}_{args.layout_id}"
    )
    repo_id = args.repo_id or f"local/{data_task_name}_{stamp}"

    result = record_session(
        machine,
        root=root,
        repo_id=repo_id,
        task=cleaned_task,
        data_task_name=data_task_name,
        layout_id=args.layout_id,
        goal_sequence=goals,
        fps=fps,
        episode_seconds=episode_seconds,
        reset_seconds=args.reset_seconds,
        confirm_episodes=not bool(args.no_confirm),
        display_data=False if args.no_display_data else (True if args.display_data else None),
        preview=bool(args.preview) and not bool(args.no_preview),
        dry_run=bool(args.dry_run),
    )
    if result["dry_run"]:
        plan = {k: v for k, v in result.items() if k != "dry_run"}
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return EXIT_OK

    stamp_now = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp_now}] 已保存 {result['accepted']}/{result['requested']} 集到 {result['root']}")
    return EXIT_OK if result["accepted"] == result["requested"] else EXIT_VALIDATION


def register_data_parser(subparsers: argparse._SubParsersAction) -> None:
    data_p = subparsers.add_parser("data", help="只读采集、归档、合并与数据集切分")
    data_sub = data_p.add_subparsers(dest="data_cmd", required=True, metavar="<action>")

    rec_p = data_sub.add_parser("record", help="只读单 CAN 采集标准 3 路数据集")
    add_machine_options(rec_p)
    rec_p.add_argument("--captures-dir", default=None)
    rec_p.add_argument("--root", default=None)
    rec_p.add_argument("--repo-id", default=None)
    rec_p.add_argument(
        "--task",
        required=True,
        help="写入 LeRobot 数据集每帧 task 字段的任务文本/自然语言指令（SmolVLA 训练与推理直接读取该字段）",
    )
    rec_p.add_argument(
        "--data-task-name",
        default=None,
        help="仅用于磁盘目录与 repo_id 的归档短名（仅允许字母/数字/下划线/点/连字符；--task 本身合规时可省略）",
    )
    rec_p.add_argument("--layout-id", required=True)
    rec_p.add_argument("--goal-region", default=None)
    rec_p.add_argument("--goal-sequence", default=None)
    rec_p.add_argument("--episodes", type=int, default=None)
    rec_p.add_argument("--episode-seconds", type=float, default=None)
    rec_p.add_argument("--fps", type=int, default=None)
    rec_p.add_argument("--reset-seconds", type=float, default=0.0, help="每集保存后的定时复位时长（秒），默认 0（使用每集前后按键确认）")
    rec_p.add_argument("--no-confirm", action="store_true", help="跳过每集开始前与结束后的按键确认")
    rec_p.add_argument("--display-data", action="store_true", help="强制开启 LeRobot Rerun 可视化（默认检测到显示器时自动开启）")
    rec_p.add_argument("--no-display-data", action="store_true", help="关闭 LeRobot Rerun 可视化")
    rec_p.add_argument("--preview", action="store_true", help="开启 OpenCV 拼帧预览（默认关闭）")
    rec_p.add_argument("--no-preview", action="store_true", help="关闭 OpenCV 拼帧预览")
    rec_p.add_argument("--dry-run", action="store_true")

    pro_p = data_sub.add_parser("promote", help="校验并归档暂存数据集")
    pro_p.add_argument("root", type=Path)
    pro_p.add_argument("--machine", default=None)
    pro_p.add_argument("--data-dir", default=None)
    pro_p.add_argument("--expect-episodes", type=int, default=None)
    pro_p.add_argument(
        "--data-task-name",
        default=None,
        help="覆盖归档目录的上一层短名（优先于 meta/piper_collection.json 中的 data_task_name）",
    )
    pro_p.add_argument("--task", default=None, help="--data-task-name 的兼容别名")
    pro_p.add_argument("--name", default=None)
    pro_p.add_argument("--dry-run", action="store_true")

    mrg_p = data_sub.add_parser("merge", help="原子合并多个标准数据集并重建注解（支持多路径与通配符）")
    mrg_p.add_argument("--out", required=True, type=Path)
    mrg_p.add_argument("--repo-id", default=None)
    mrg_p.add_argument("--data-task-name", default=None, help="覆盖合并后写入 piper_collection.json 的归档短名")
    mrg_p.add_argument("--plan", action="store_true")
    mrg_p.add_argument("sources", nargs="+", help="源数据集路径或通配符（如 /path/to/datasets/*）")

    rel_p = data_sub.add_parser("relabel", help="创建数据集副本并改写自然语言 task，与新采集格式对齐")
    rel_p.add_argument("source", type=Path, help="源数据集根目录（只读，不修改原目录）")
    rel_p.add_argument("--out", required=True, type=Path, help="副本输出目录（必须不存在）")
    rel_p.add_argument("--task", required=True, help="写入副本的 LeRobot task 自然语言指令")
    rel_p.add_argument("--data-task-name", default=None, help="写入副本 piper_collection.json 的归档短名")
    rel_p.add_argument("--repo-id", default=None)
    rel_p.add_argument("--plan", action="store_true")

    spl_p = data_sub.add_parser("split", help="按索引、layout_id 或 goal_region 计算训练/留出集")
    spl_p.add_argument("root", type=Path)
    spl_p.add_argument("--holdout-episodes", default="")
    spl_p.add_argument("--holdout-layout-ids", default="")
    spl_p.add_argument("--holdout-goal-regions", default="")

    val_p = data_sub.add_parser("validate", help="校验标准 3 路数据集完整性")
    val_p.add_argument("root", type=Path)
    val_p.add_argument("--expect-episodes", type=int, default=None)


def handle_data(args: argparse.Namespace) -> int:
    cmd = args.data_cmd
    if cmd == "record":
        return _run_data_record(args)
    if cmd == "promote":
        from piper_suite.data.collect import promote_dataset

        machine = resolve_machine_config(args.machine, data_dir_override=args.data_dir)
        target = promote_dataset(
            args.root,
            machine.data_dir,
            expect_episodes=args.expect_episodes,
            data_task_name_override=args.data_task_name,
            task_override=args.task,
            name_override=args.name,
            dry_run=args.dry_run,
        )
        print(json.dumps({"target": str(target), "dry_run": args.dry_run}, ensure_ascii=False))
        return EXIT_OK
    if cmd == "merge":
        from piper_suite.data.merge import merge_datasets

        res = merge_datasets(
            args.sources,
            args.out,
            repo_id=args.repo_id,
            data_task_name=args.data_task_name,
            plan_only=args.plan,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return EXIT_OK
    if cmd == "relabel":
        from piper_suite.data.relabel import copy_and_relabel_dataset

        res = copy_and_relabel_dataset(
            args.source,
            args.out,
            task=args.task,
            data_task_name=args.data_task_name,
            repo_id=args.repo_id,
            plan_only=args.plan,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return EXIT_OK
    if cmd == "split":
        from piper_suite.data.split import compute_split

        eps = [int(x) for x in args.holdout_episodes.split(",") if x.strip()]
        layouts = [x.strip() for x in args.holdout_layout_ids.split(",") if x.strip()]
        regions = [x.strip() for x in args.holdout_goal_regions.split(",") if x.strip()]
        split = compute_split(
            args.root,
            holdout_episodes=eps,
            holdout_layout_ids=layouts,
            holdout_goal_regions=regions,
        )
        print(
            json.dumps(
                {
                    "total_episodes": split.total_episodes,
                    "train_episodes": list(split.train_episodes),
                    "holdout_episodes": list(split.holdout_episodes),
                    "holdout_by_rule": split.holdout_by_rule,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return EXIT_OK
    if cmd == "validate":
        from piper_suite.data.validate import validate_dataset

        report = validate_dataset(args.root, expect_episodes=args.expect_episodes)
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return EXIT_OK if report.ok else EXIT_VALIDATION
    raise ValidationError(f"未知 data 子命令：{cmd}")
