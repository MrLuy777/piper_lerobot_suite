"""`piper-suite data` subcommand handlers."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import time
from pathlib import Path

from piper_suite.cli.common import add_machine_options, resolve_machine_config
from piper_suite.errors import EXIT_OK, EXIT_VALIDATION, ValidationError

VALID_GOAL_REGIONS = frozenset({"left", "center", "right"})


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
    from piper_suite.data.collect import (
        EpisodeWriter,
        SampleSynchronizer,
        append_episode_annotation,
        capture_frames,
        write_collection_spec,
    )
    from piper_suite.hardware.camera import CameraPreview, OpenCVCamera
    from piper_suite.hardware.can import PiperConnection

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

    stamp = time.strftime("%Y%m%d_%H%M")
    root = (
        Path(args.root).expanduser().resolve()
        if args.root
        else machine.captures_dir / f"{stamp}_{args.task}_{args.layout_id}"
    )
    repo_id = args.repo_id or f"local/{args.task}_{stamp}"

    plan = {
        "can": machine.can_interface,
        "root": str(root),
        "repo_id": repo_id,
        "episodes": episodes,
        "goal_sequence": goals,
        "task": args.task,
        "layout_id": args.layout_id,
        "episode_seconds": episode_seconds,
        "fps": fps,
        "external_camera": {
            "path": machine.external_camera.path,
            "width": machine.external_camera.width,
            "height": machine.external_camera.height,
            "fps": machine.external_camera.fps,
            "fourcc": machine.external_camera.fourcc,
        },
        "wrist_camera": {
            "path": machine.wrist_camera.path,
            "width": machine.wrist_camera.width,
            "height": machine.wrist_camera.height,
            "fps": machine.wrist_camera.fps,
            "fourcc": machine.wrist_camera.fourcc,
        },
        "read_only_can": True,
    }
    if args.dry_run:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return EXIT_OK
    if root.exists():
        raise ValidationError(f"输出目录已存在：{root}")

    conn = PiperConnection(machine.can_interface)
    cameras: dict[str, OpenCVCamera] = {}
    preview = CameraPreview() if args.preview else None
    sync = SampleSynchronizer()
    writer: EpisodeWriter | None = None
    accepted = 0
    try:
        cameras["external"] = OpenCVCamera.from_config(machine.external_camera)
        cameras["wrist"] = OpenCVCamera.from_config(machine.wrist_camera)
        conn.connect()
        conn.wait_fresh(timeout_s=10.0, min_hz=1.0)

        writer = EpisodeWriter.create(
            repo_id=repo_id,
            root=root,
            fps=fps,
            external_shape=(machine.external_camera.height, machine.external_camera.width),
            wrist_shape=(machine.wrist_camera.height, machine.wrist_camera.width),
            use_videos=True,
        )
        write_collection_spec(root, plan)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            def read_sample():
                futs = {name: pool.submit(cam.read) for name, cam in cameras.items()}
                frames = {name: fut.result() for name, fut in futs.items()}
                arm = conn.read_frame()
                sample = sync.build(arm, frames, host_timestamp=time.time())
                if preview is not None:
                    preview.show(frames)
                return sample

            while accepted < episodes:
                goal = goals[accepted]
                input(f"\nEpisode {accepted + 1}/{episodes}, target={goal}. 复位后按回车开始采集: ")
                try:
                    capture_frames(
                        writer,
                        read_sample,
                        task=args.task,
                        frame_count=round(episode_seconds * fps),
                        fps=fps,
                    )
                except KeyboardInterrupt:
                    writer.discard_episode()
                    print("\n已放弃本集。")
                    break
                decision = input("保存本集? [s]ave / [r]edo / [q]uit: ").strip().lower()
                if decision in {"s", "save", ""}:
                    writer.save_episode()
                    append_episode_annotation(
                        root,
                        accepted,
                        goal_region=goal,
                        layout_id=args.layout_id,
                        task=args.task,
                    )
                    accepted += 1
                else:
                    writer.discard_episode()
                    if decision in {"q", "quit"}:
                        break
        writer.finalize()
    finally:
        if preview is not None:
            preview.close()
        for cam in cameras.values():
            cam.close()
        conn.disconnect()

    print(f"已保存 {accepted}/{episodes} 集到 {root}")
    return EXIT_OK if accepted == episodes else EXIT_VALIDATION


def register_data_parser(subparsers: argparse._SubParsersAction) -> None:
    data_p = subparsers.add_parser("data", help="只读采集、归档、合并与数据集切分")
    data_sub = data_p.add_subparsers(dest="data_cmd", required=True, metavar="<action>")

    rec_p = data_sub.add_parser("record", help="只读单 CAN 采集标准 3 路数据集")
    add_machine_options(rec_p)
    rec_p.add_argument("--captures-dir", default=None)
    rec_p.add_argument("--root", default=None)
    rec_p.add_argument("--repo-id", default=None)
    rec_p.add_argument("--task", required=True)
    rec_p.add_argument("--layout-id", required=True)
    rec_p.add_argument("--goal-region", default=None)
    rec_p.add_argument("--goal-sequence", default=None)
    rec_p.add_argument("--episodes", type=int, default=None)
    rec_p.add_argument("--episode-seconds", type=float, default=None)
    rec_p.add_argument("--fps", type=int, default=None)
    rec_p.add_argument("--preview", action="store_true")
    rec_p.add_argument("--dry-run", action="store_true")

    pro_p = data_sub.add_parser("promote", help="校验并归档暂存数据集")
    pro_p.add_argument("root", type=Path)
    pro_p.add_argument("--machine", default=None)
    pro_p.add_argument("--data-dir", default=None)
    pro_p.add_argument("--expect-episodes", type=int, default=None)
    pro_p.add_argument("--task", default=None)
    pro_p.add_argument("--name", default=None)
    pro_p.add_argument("--dry-run", action="store_true")

    mrg_p = data_sub.add_parser("merge", help="原子合并多个标准数据集并重建注解")
    mrg_p.add_argument("--out", required=True, type=Path)
    mrg_p.add_argument("--repo-id", default=None)
    mrg_p.add_argument("--plan", action="store_true")
    mrg_p.add_argument("sources", nargs="+", type=Path)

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
            task_override=args.task,
            name_override=args.name,
            dry_run=args.dry_run,
        )
        print(json.dumps({"target": str(target), "dry_run": args.dry_run}, ensure_ascii=False))
        return EXIT_OK
    if cmd == "merge":
        from piper_suite.data.merge import merge_datasets

        res = merge_datasets(args.sources, args.out, repo_id=args.repo_id, plan_only=args.plan)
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
