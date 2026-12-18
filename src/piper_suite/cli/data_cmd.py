"""`piper-suite data` subcommand handlers."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from piper_suite.cli.common import resolve_machine_config
from piper_suite.errors import EXIT_OK, EXIT_VALIDATION, ValidationError


def _run_data_record(args: argparse.Namespace) -> int:
    from piper_suite.config.experiment import load_record_experiment
    from piper_suite.data.collect import record_session

    rec_cfg = load_record_experiment(args.config)
    machine = resolve_machine_config(
        args.machine,
        captures_dir_override=rec_cfg.captures_dir,
        require_config=True,
    )
    stamp = time.strftime("%Y%m%d_%H%M")
    root = (
        rec_cfg.root
        if rec_cfg.root is not None
        else machine.captures_dir / f"{stamp}_{rec_cfg.data_task_name}_{rec_cfg.layout_id}"
    )
    repo_id = rec_cfg.repo_id or f"local/{rec_cfg.data_task_name}_{stamp}"

    result = record_session(
        machine,
        root=root,
        repo_id=repo_id,
        task=rec_cfg.task,
        data_task_name=rec_cfg.data_task_name,
        layout_id=rec_cfg.layout_id,
        goal_sequence=list(rec_cfg.goal_sequence),
        fps=rec_cfg.fps,
        episode_seconds=rec_cfg.episode_seconds,
        reset_seconds=rec_cfg.reset_seconds,
        confirm_episodes=rec_cfg.confirm_episodes,
        display_data=rec_cfg.display_data,
        preview=rec_cfg.preview,
        dry_run=bool(args.dry_run),
        config_source_path=args.config,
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

    rec_p = data_sub.add_parser("record", help="只读单 CAN 采集标准 3 路数据集（配置驱动）")
    rec_p.add_argument(
        "--config",
        required=True,
        type=Path,
        help="采集实验配置 YAML（如 configs/experiments/record.local.yaml）",
    )
    rec_p.add_argument(
        "--machine",
        default=None,
        help="本机硬件配置文件（默认自动查找 configs/machine.toml）",
    )
    rec_p.add_argument("--dry-run", action="store_true", help="只解析并打印采集计划 JSON，不连接硬件、不写文件")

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
