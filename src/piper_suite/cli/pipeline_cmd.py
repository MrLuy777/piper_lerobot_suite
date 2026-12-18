"""`piper-suite train|eval-offline|replay|infer` subcommand handlers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from piper_suite.cli.common import (
    add_machine_options,
    confirm_word,
    resolve_machine_config,
)
from piper_suite.errors import EXIT_OK, EXIT_RUNTIME
from piper_suite.specs import FAILURE_MODES


def register_pipeline_parsers(subparsers: argparse._SubParsersAction) -> None:
    train_p = subparsers.add_parser("train", help="策略训练与训练烟测")
    train_p.add_argument("--config", required=True, type=Path)
    train_p.add_argument("--dataset-root", default=None)
    train_p.add_argument("--output-parent", default=None)
    train_p.add_argument(
        "--train-task-name",
        "--task-name",
        dest="train_task_name",
        default=None,
        help="覆盖 YAML 的 experiment.train_task_name（仅用于输出目录与运行名）",
    )
    train_p.add_argument("--steps", type=int, default=None)
    train_p.add_argument("--batch-size", type=int, default=None)
    train_p.add_argument("--precision", default=None, choices=("auto", "bf16", "fp16", "fp32"))
    train_p.add_argument("--eval-config", default=None, type=Path)
    train_p.add_argument("--plan", action="store_true")

    smoke_p = subparsers.add_parser("train-smoke", help="免 YAML 直接对数据集做短步数训练烟测")
    smoke_p.add_argument("dataset_root", type=Path, help="已采集并校验通过的数据集根目录")
    smoke_p.add_argument("--steps", type=int, default=20)
    smoke_p.add_argument("--device", default="cpu", choices=("auto", "cpu", "cuda"))
    smoke_p.add_argument("--batch-size", type=int, default=2)
    smoke_p.add_argument("--repo-id", default=None)
    smoke_p.add_argument("--output-dir", default=None, type=Path)
    smoke_p.add_argument("--output-parent", default="runs")
    smoke_p.add_argument("--captures-dir", default=None)
    smoke_p.add_argument("--plan", action="store_true")

    eval_p = subparsers.add_parser("eval-offline", help="离线多维度开环误差评估")
    eval_p.add_argument("--config", required=True, type=Path)
    eval_p.add_argument("--run", default=None)
    eval_p.add_argument("--device", default="auto")
    eval_p.add_argument("--batch-size", type=int, default=16)
    eval_p.add_argument("--allow-train", action="store_true")
    eval_p.add_argument("--plan", action="store_true")

    rep_p = subparsers.add_parser("replay", help="数据集动作轨迹回放验证")
    add_machine_options(rep_p)
    rep_p.add_argument("--dataset", required=True, type=Path)
    rep_p.add_argument("--episode", type=int, default=0)
    rep_p.add_argument("--fps", type=float, default=None)
    rep_p.add_argument("--speed-mode", default="auto", choices=("auto", "fixed"))
    rep_p.add_argument("--speed", type=int, default=80)
    rep_p.add_argument("--speed-min", type=int, default=3)
    rep_p.add_argument("--speed-gain", type=float, default=1.0)
    rep_p.add_argument("--max-joint-spd", type=float, default=3.0)
    rep_p.add_argument("--joint-step-rad", type=float, default=0.08)
    rep_p.add_argument("--gripper-interval", type=float, default=0.1)
    rep_p.add_argument("--max-start-delta", type=float, default=15.0)
    rep_p.add_argument("--captures-dir", default=None)
    rep_p.add_argument("--run-dir", default=None, type=Path)
    rep_p.add_argument("--record", action="store_true")
    rep_p.add_argument("--dry-run", action="store_true")
    rep_p.add_argument("--yes", action="store_true")

    inf_p = subparsers.add_parser("infer", help="实机影子与闭环推理")
    add_machine_options(inf_p)
    inf_p.add_argument("--checkpoint", required=True, type=Path)
    inf_p.add_argument("--dataset", default=None, type=Path)
    inf_p.add_argument("--execute", action="store_true")
    inf_p.add_argument("--fps", type=float, default=None, help="默认继承训练集 meta/info.json 的 fps")
    inf_p.add_argument("--seconds", type=float, default=20.0)
    inf_p.add_argument("--episodes", type=int, default=1)
    inf_p.add_argument("--n-action-steps", type=int, default=None)
    inf_p.add_argument(
        "--temporal-ensemble-coeff",
        type=float,
        default=None,
        help="ACT 时序集成平滑系数（如 0.01；启用时自动将 n_action_steps 设为 1）",
    )
    inf_p.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda"))
    inf_p.add_argument("--seed", type=int, default=1000)
    inf_p.add_argument(
        "--task",
        default=None,
        help="自然语言任务指令（SmolVLA 等语言条件模型使用；单任务数据集可自动推导）",
    )
    inf_p.add_argument("--max-clip-streak", type=int, default=10)
    inf_p.add_argument("--predict-limit-ms", type=float, default=1000.0)
    inf_p.add_argument("--speed-mode", default="auto", choices=("auto", "fixed"))
    inf_p.add_argument("--speed", type=int, default=80)
    inf_p.add_argument("--speed-min", type=int, default=3)
    inf_p.add_argument("--speed-gain", type=float, default=1.0)
    inf_p.add_argument("--max-joint-spd", type=float, default=3.0)
    inf_p.add_argument("--joint-step-rad", type=float, default=0.08)
    inf_p.add_argument("--gripper-interval", type=float, default=0.1)
    inf_p.add_argument("--no-gripper", action="store_true")
    inf_p.add_argument("--record", action="store_true")
    inf_p.add_argument("--captures-dir", default=None)
    inf_p.add_argument("--run-dir", default=None, type=Path)
    inf_p.add_argument("--layout", default="")
    inf_p.add_argument("--operator", default="")
    inf_p.add_argument("--label", default=None, choices=("success", "fail"))
    inf_p.add_argument("--failure-mode", default=None, choices=FAILURE_MODES)
    inf_p.add_argument("--no-label", action="store_true")
    inf_p.add_argument("--plan", action="store_true")
    inf_p.add_argument("--yes", action="store_true")


def handle_train(args: argparse.Namespace) -> int:
    from piper_suite.pipeline.eval_offline import run_offline_eval
    from piper_suite.pipeline.train import run_training

    result = run_training(
        args.config,
        dataset_root_override=args.dataset_root,
        output_parent_override=args.output_parent,
        task_name_override=args.train_task_name,
        steps_override=args.steps,
        batch_size_override=args.batch_size,
        precision_override=args.precision,
        plan_only=args.plan,
        repo_root=Path.cwd(),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not args.plan and args.eval_config is not None:
        eval_res = run_offline_eval(args.eval_config, run_override=result["output_dir"])
        print(json.dumps(eval_res, ensure_ascii=False, indent=2))
    return EXIT_OK


def handle_train_smoke(args: argparse.Namespace) -> int:
    from piper_suite.pipeline.train import run_smoke_training

    result = run_smoke_training(
        args.dataset_root,
        steps=args.steps,
        device=args.device,
        batch_size=args.batch_size,
        repo_id=args.repo_id,
        output_dir=args.output_dir,
        output_parent=args.output_parent,
        captures_dir=args.captures_dir,
        plan_only=args.plan,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return EXIT_OK


def handle_eval_offline(args: argparse.Namespace) -> int:
    from piper_suite.pipeline.eval_offline import run_offline_eval

    result = run_offline_eval(
        args.config,
        run_override=args.run,
        device=args.device,
        batch_size=args.batch_size,
        allow_train=args.allow_train,
        plan_only=args.plan,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return EXIT_OK


def handle_replay(args: argparse.Namespace) -> int:
    from piper_suite.adapter.robot import (
        PiperFollower,
        PiperFollowerConfig,
        SafetyConfig,
    )
    from piper_suite.pipeline.replay import run_replay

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
    if not args.dry_run and not confirm_word("REPLAY", yes=args.yes):
        print("[取消] 未收到 REPLAY")
        return EXIT_RUNTIME
    robot = PiperFollower(
        PiperFollowerConfig.from_machine_config(
            machine,
            execute=True,
            safety=SafetyConfig(
                speed_mode=args.speed_mode,
                speed=args.speed,
                speed_min=args.speed_min,
                speed_gain=args.speed_gain,
                max_joint_spd=args.max_joint_spd,
                joint_step_rad=args.joint_step_rad,
                gripper_interval_s=args.gripper_interval,
            ),
        )
    )
    result = run_replay(
        robot,
        args.dataset,
        episode=args.episode,
        fps_override=args.fps,
        max_start_delta_deg=args.max_start_delta,
        run_dir=args.run_dir,
        captures_dir=machine.captures_dir,
        record_video=args.record,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return EXIT_OK


def handle_infer(args: argparse.Namespace) -> int:
    from piper_suite.adapter.robot import (
        PiperFollower,
        PiperFollowerConfig,
        SafetyConfig,
    )
    from piper_suite.pipeline.infer import run_inference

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
    if args.execute and not args.plan and not confirm_word("ROLLOUT", yes=args.yes):
        print("[取消] 未收到 ROLLOUT")
        return EXIT_RUNTIME

    robot = PiperFollower(
        PiperFollowerConfig.from_machine_config(
            machine,
            execute=bool(args.execute),
            safety=SafetyConfig(
                speed_mode=args.speed_mode,
                speed=args.speed,
                speed_min=args.speed_min,
                speed_gain=args.speed_gain,
                max_joint_spd=args.max_joint_spd,
                joint_step_rad=args.joint_step_rad,
                gripper_interval_s=args.gripper_interval,
                disable_gripper=bool(args.no_gripper),
            ),
        )
    )

    def labeler(_ep: int, _stop_reason: str):
        if args.no_label:
            return None, None
        if args.label == "success":
            return True, None
        if args.label == "fail":
            return False, args.failure_mode
        return None, None

    summary = run_inference(
        robot,
        args.checkpoint,
        dataset_root=args.dataset,
        fps=args.fps,
        seconds=args.seconds,
        episodes=args.episodes,
        n_action_steps=args.n_action_steps,
        temporal_ensemble_coeff=args.temporal_ensemble_coeff,
        device=args.device,
        seed=args.seed,
        max_clip_streak=args.max_clip_streak,
        predict_limit_ms=args.predict_limit_ms,
        record_video=args.record,
        run_dir=args.run_dir,
        captures_dir=machine.captures_dir,
        layout=args.layout,
        operator=args.operator,
        repo_root=Path.cwd(),
        task=args.task,
        episode_labeler=labeler if (args.label or args.no_label) else None,
        plan_only=args.plan,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.plan:
        return EXIT_OK
    bad = [ep for ep in summary.get("episodes", []) if ep.get("stop_reason") not in {"done", "interrupt"}]
    return EXIT_RUNTIME if bad else EXIT_OK
