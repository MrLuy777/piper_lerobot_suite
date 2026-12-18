"""Real-robot inference pipeline (shadow and closed-loop rollout) with structured eval."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from piper_suite.adapter.policy import PolicyRunner
from piper_suite.adapter.robot import PiperFollower
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.safety import (
    action_statistics,
    envelope_from_stats,
    intersect_limits,
)
from piper_suite.pipeline.recorder import AsyncVideoAndLogRecorder
from piper_suite.specs import (
    ARM_NAMES,
    FAILURE_MODES,
    IMAGE_EXTERNAL_KEY,
    IMAGE_WRIST_KEY,
    STATE_KEY,
)

AUTO_FAILURE_MAP: dict[str, str] = {
    "stale": "中途停",
    "camera_stale": "中途停",
    "predict_timeout": "中途停",
    "clip_streak": "越界",
}


def resolve_dataset_root(checkpoint: Path | str, override: str | Path | None = None) -> Path:
    """Resolve training dataset root from CLI override or checkpoint ``train_config.json``."""
    if override:
        root = Path(override).expanduser()
    else:
        ckpt = Path(checkpoint)
        train_cfg = ckpt / "train_config.json"
        if not train_cfg.is_file():
            raise ValidationError(f"缺 train_config.json，无法推导数据集：{train_cfg}；请指定 --dataset")
        data = json.loads(train_cfg.read_text(encoding="utf-8"))
        raw_root = (data.get("dataset") or {}).get("root") or ""
        if not raw_root:
            raise ValidationError("train_config.json 中缺少 dataset.root；请指定 --dataset")
        root = Path(raw_root).expanduser()
    resolved = root.resolve()
    if not (resolved / "meta" / "stats.json").is_file():
        raise ValidationError(f"不是有效的 LeRobot 数据集根（缺 meta/stats.json）：{resolved}")
    return resolved


def resolve_control_fps(fps_override: float | None, dataset_root: Path) -> float:
    """Inherit control ``fps`` from dataset ``meta/info.json`` when not explicitly set (P2-5.2)."""
    if fps_override is not None:
        fps = float(fps_override)
        if fps <= 0:
            raise ValidationError(f"--fps 必须大于 0，当前为 {fps}")
        return fps

    info_path = dataset_root / "meta" / "info.json"
    if not info_path.is_file():
        raise ValidationError(f"缺少 meta/info.json，无法继承采集 fps：{info_path}")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    fps = float(info.get("fps") or 0)
    if fps <= 0:
        raise ValidationError(f"meta/info.json 中的 fps 无效：{fps}")
    return fps


def resolve_infer_task(
    task_override: str | None,
    dataset_root: Path,
    runner: PolicyRunner,
) -> str:
    """Resolve the inference language ``task`` from CLI override or dataset metadata."""
    if task_override is not None and task_override.strip():
        return task_override.strip()

    tasks_parquet = dataset_root / "meta" / "tasks.parquet"
    if tasks_parquet.is_file():
        import pyarrow.parquet as pq

        table = pq.read_table(tasks_parquet)
        tasks: list[str] = []
        for col_name in ("task", "__index_level_0__"):
            if col_name in table.column_names:
                tasks = [str(v).strip() for v in table[col_name].to_pylist() if str(v).strip()]
                break
        unique_tasks = sorted(set(tasks))
        if len(unique_tasks) == 1 and unique_tasks[0] != "mixed":
            return unique_tasks[0]
        if len(unique_tasks) > 1 and runner.uses_language_task:
            raise ValidationError("多任务数据集进行 VLA 推理时必须通过 --task 指定目标自然语言指令")

    spec_path = dataset_root / "meta" / "piper_collection.json"
    if spec_path.is_file():
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            spec_task = str(spec.get("task") or "").strip()
            if spec_task and spec_task != "mixed":
                return spec_task
        except (OSError, json.JSONDecodeError):
            pass

    if runner.uses_language_task:
        raise ValidationError("当前策略需要自然语言 task，请通过 --task 指定目标指令")
    return ""


def _resolve_limits_and_band(dataset_root: Path) -> tuple[list[tuple[float, float]], dict | None]:
    stats = json.loads((dataset_root / "meta" / "stats.json").read_text(encoding="utf-8"))
    limits = intersect_limits(envelope_from_stats(stats))
    action_stats = stats.get("action") or {}
    band = None
    if isinstance(action_stats.get("q01"), list) and isinstance(action_stats.get("q99"), list):
        band = {
            "q01": [float(v) for v in action_stats["q01"]],
            "q99": [float(v) for v in action_stats["q99"]],
        }
    return limits, band


def _make_infer_dir(parent: Path, execute: bool, checkpoint: Path) -> Path:
    mode = "rollout" if execute else "shadow"
    tag = checkpoint.parent.name or "ckpt"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = parent / f"{stamp}_infer_{mode}_{tag}"
    seq = 1
    while out.exists():
        seq += 1
        out = parent / f"{stamp}_infer_{mode}_{tag}_s{seq}"
    out.mkdir(parents=True, exist_ok=False)
    return out


def _git_commit(repo_root: Path | None) -> str:
    if repo_root is None:
        return ""
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    except OSError:
        return ""


def _build_policy_observation(state: np.ndarray, camera_frames: dict[str, Any]) -> dict[str, np.ndarray]:
    return {
        STATE_KEY: state,
        IMAGE_EXTERNAL_KEY: camera_frames["external"].image,
        IMAGE_WRIST_KEY: camera_frames["wrist"].image,
    }


def _resolve_episode_outcome(
    ep_idx: int,
    stop_reason: str,
    episode_labeler: Callable[[int, str], tuple[bool | None, str | None]] | None,
    failure_counts: dict[str, int],
) -> tuple[bool | None, str | None]:
    success: bool | None = None
    failure_mode: str | None = AUTO_FAILURE_MAP.get(stop_reason)
    if episode_labeler is not None:
        labeled_ok, labeled_mode = episode_labeler(ep_idx, stop_reason)
        success = labeled_ok
        if labeled_mode is not None:
            failure_mode = labeled_mode

    if success is False:
        if failure_mode is None:
            failure_mode = "未完成"
        if failure_mode not in FAILURE_MODES:
            raise ValidationError(
                f"未知失败模式 {failure_mode!r}，只接受 {list(FAILURE_MODES)}"
            )
        failure_counts[failure_mode] += 1
    elif success is True:
        failure_mode = None
    elif failure_mode is not None:
        success = False
        failure_counts[failure_mode] += 1
    return success, failure_mode


def _run_single_episode(
    *,
    ep_idx: int,
    robot: PiperFollower,
    runner: PolicyRunner,
    recorder: AsyncVideoAndLogRecorder,
    out_dir: Path,
    control_fps: float,
    total_steps: int | None,
    max_clip_streak: int,
    predict_limit_ms: float,
    record_video: bool,
    band: dict | None,
    episode_labeler: Callable[[int, str], tuple[bool | None, str | None]] | None,
    failure_counts: dict[str, int],
    task: str = "",
    mono: Callable[[], float],
    sleep: Callable[[float], None],
) -> tuple[dict[str, Any], bool]:
    runner.reset()
    ep_video = (
        AsyncVideoAndLogRecorder(
            video_path=out_dir / f"episode{ep_idx}.mp4",
            video_fps=control_fps,
        )
        if record_video
        else None
    )

    period = 1.0 / control_fps
    window = max(runner.n_action_steps, 1)
    hit_positions = [0] * window
    clip_limit_steps = 0
    clip_step_steps = 0
    streak = 0
    max_streak = 0
    late_steps = 0
    refill_steps = 0
    predict_times: list[float] = []
    action_rows: list[list[float]] = []
    cmd_rows: list[list[float]] = []
    steps = 0
    stop_reason = "done"
    stop_detail: dict[str, Any] | None = None
    interrupted = False
    ep_started_wall = mono()
    next_tick = ep_started_wall

    try:
        while True:
            if total_steps is not None and steps >= total_steps:
                break
            delay = next_tick - mono()
            if delay > 0:
                sleep(delay)
            tick_started = time.perf_counter()

            try:
                bundle = robot.get_observation_bundle()
            except RuntimeFailure as exc:
                msg = str(exc)
                stop_reason = "camera_stale" if "相机" in msg else "stale"
                stop_detail = {"error": msg}
                break

            obs = _build_policy_observation(bundle.state, bundle.camera_frames)
            pred = runner.predict(obs, task=task)
            predict_times.append(pred.latency_ms)
            if pred.refilled:
                refill_steps += 1
            if pred.latency_ms > predict_limit_ms:
                stop_reason = "predict_timeout"
                stop_detail = {"predict_ms": round(pred.latency_ms, 2)}
                break

            cmd_res = robot.send_vector_action(
                pred.action.tolist(),
                now_s=bundle.host_time_s,
                current_state=bundle.state,
            )
            if cmd_res.limit_hits:
                clip_limit_steps += 1
            if cmd_res.step_hits:
                clip_step_steps += 1
                hit_positions[steps % window] += 1
                streak += 1
                max_streak = max(max_streak, streak)
            else:
                streak = 0

            if streak > max_clip_streak:
                stop_reason = "clip_streak"
                stop_detail = {"streak": streak, "max_clip_streak": max_clip_streak}
                break

            action_rows.append([float(v) for v in pred.action])
            cmd_rows.append([float(v) for v in cmd_res.command])

            step_ms = (time.perf_counter() - tick_started) * 1000.0
            recorder.submit(
                {
                    "episode": ep_idx,
                    "i": steps,
                    "t": round(bundle.host_time_s, 6),
                    "ep_s": round(steps / control_fps, 4),
                    "refill": pred.refilled,
                    "predict_ms": round(pred.latency_ms, 2),
                    "step_ms": round(step_ms, 2),
                    "state_age_s": round(bundle.state_age_s, 5),
                    "camera_age_s": round(bundle.camera_age_s, 5),
                    "camera_skew_s": round(bundle.camera_skew_s, 5),
                    "state": [round(float(v), 4) for v in bundle.state],
                    "action": [round(float(v), 4) for v in pred.action],
                    "cmd": [round(float(v), 4) for v in cmd_res.command],
                    "clip": {"limit": cmd_res.limit_hits, "step": cmd_res.step_hits, "streak": streak},
                    "sent": cmd_res.sent,
                    "speed": cmd_res.speed_pct,
                    "gripper_sent": cmd_res.gripper_sent,
                }
            )
            if ep_video is not None:
                ep_video.submit(frames=bundle.camera_frames)

            steps += 1
            next_tick += period
            now_mono = mono()
            if next_tick < now_mono:
                late_steps += int((now_mono - next_tick) / period) + 1
                next_tick = now_mono + period
    except KeyboardInterrupt:
        stop_reason = "interrupt"
        interrupted = True
    finally:
        if ep_video is not None:
            ep_video.close()

    wall_s = mono() - ep_started_wall
    success, failure_mode = _resolve_episode_outcome(ep_idx, stop_reason, episode_labeler, failure_counts)
    return (
        {
            "episode": ep_idx,
            "steps": steps,
            "duration_s": round(steps / control_fps, 2),
            "wall_s": round(wall_s, 2),
            "ach_fps": round(steps / wall_s, 2) if wall_s > 0 else 0.0,
            "late_steps": late_steps,
            "refill_steps": refill_steps,
            "predict_ms": {
                "p50": round(float(np.percentile(predict_times, 50)), 2) if predict_times else None,
                "p95": round(float(np.percentile(predict_times, 95)), 2) if predict_times else None,
                "max": round(float(max(predict_times)), 2) if predict_times else None,
            },
            "clip": {
                "limit_steps": clip_limit_steps,
                "step_steps": clip_step_steps,
                "max_streak": max_streak,
                "hit_positions": hit_positions,
            },
            "action": action_statistics(action_rows, band) if action_rows else None,
            "first_chunk": action_statistics(action_rows[:window], band) if action_rows else None,
            "cmd": action_statistics(cmd_rows, band) if cmd_rows else None,
            "stop_reason": stop_reason,
            "stop_detail": stop_detail,
            "success": success,
            "failure_mode": failure_mode,
        },
        interrupted,
    )


def run_inference(
    robot: PiperFollower,
    checkpoint: Path | str,
    *,
    dataset_root: Path | str | None = None,
    fps: float | None = None,
    seconds: float = 20.0,
    episodes: int = 1,
    n_action_steps: int | None = None,
    temporal_ensemble_coeff: float | None = None,
    device: str = "auto",
    seed: int = 1000,
    max_clip_streak: int = 10,
    predict_limit_ms: float = 1000.0,
    record_video: bool = False,
    run_dir: Path | None = None,
    captures_dir: Path | str = "captures",
    layout: str = "",
    operator: str = "",
    task: str | None = None,
    repo_root: Path | None = None,
    episode_labeler: Callable[[int, str], tuple[bool | None, str | None]] | None = None,
    runner_override: PolicyRunner | None = None,
    plan_only: bool = False,
    mono: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run shadow or closed-loop policy inference via ``PiperFollower`` & ``PolicyRunner``."""
    import torch

    ckpt_path = Path(checkpoint).expanduser().resolve()
    ds_root = resolve_dataset_root(ckpt_path, dataset_root)
    control_fps = resolve_control_fps(fps, ds_root)
    limits, band = _resolve_limits_and_band(ds_root)

    if episodes < 1:
        raise ValidationError(f"episodes 必须是正整数，当前为 {episodes}")
    if seconds < 0:
        raise ValidationError(f"seconds 不能为负，当前为 {seconds}")

    runner = runner_override or PolicyRunner.from_pretrained(
        ckpt_path,
        device=device,
        n_action_steps=n_action_steps,
        temporal_ensemble_coeff=temporal_ensemble_coeff,
    )
    resolved_task = resolve_infer_task(task, ds_root, runner)
    expected_cams = {name: (cfg.height, cfg.width) for name, cfg in robot.config.cameras.items()}
    contract_problems = runner.validate_contract(expected_cams)
    if contract_problems:
        raise ValidationError("checkpoint 输入契约不符：\n  - " + "\n  - ".join(contract_problems))

    robot.config.safety.limits = limits
    robot.config.safety.control_fps = control_fps
    mode = "rollout" if robot.config.execute else "shadow"

    if plan_only:
        return {
            "plan_only": True,
            "mode": mode,
            "checkpoint": str(ckpt_path),
            "dataset": str(ds_root),
            "policy_type": runner.policy_type,
            "task": resolved_task,
            "fps": control_fps,
            "chunk_size": runner.chunk_size,
            "n_action_steps": runner.n_action_steps,
            "temporal_ensemble_coeff": getattr(runner.policy.config, "temporal_ensemble_coeff", None),
            "episodes": episodes,
            "seconds": seconds,
            "limits": [
                {"name": name, "low": lo, "high": hi}
                for name, (lo, hi) in zip(ARM_NAMES, limits, strict=True)
            ],
        }

    torch.manual_seed(seed)
    np.random.seed(seed)

    out_dir = run_dir or _make_infer_dir(Path(captures_dir), robot.config.execute, ckpt_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    started_connected = robot.is_connected
    if not started_connected:
        robot.connect()

    episode_results: list[dict[str, Any]] = []
    failure_counts: dict[str, int] = dict.fromkeys(FAILURE_MODES, 0)
    total_steps = round(seconds * control_fps) if seconds > 0 else None

    recorder = AsyncVideoAndLogRecorder(jsonl_path=out_dir / "infer.jsonl")
    interrupted = False
    try:
        for ep_idx in range(episodes):
            ep_result, ep_interrupted = _run_single_episode(
                ep_idx=ep_idx,
                robot=robot,
                runner=runner,
                recorder=recorder,
                out_dir=out_dir,
                control_fps=control_fps,
                total_steps=total_steps,
                max_clip_streak=max_clip_streak,
                predict_limit_ms=predict_limit_ms,
                record_video=record_video,
                band=band,
                episode_labeler=episode_labeler,
                failure_counts=failure_counts,
                task=resolved_task,
                mono=mono,
                sleep=sleep,
            )
            episode_results.append(ep_result)
            if ep_interrupted:
                interrupted = True
                break
    finally:
        recorder.close()
        if not started_connected and robot.is_connected:
            robot.disconnect()

    labeled = [ep for ep in episode_results if ep["success"] is not None]
    successes = sum(1 for ep in labeled if ep["success"] is True)
    success_rate = round(successes / len(labeled), 4) if labeled else None

    safety = robot.config.safety
    summary = {
        "schema_version": 2,
        "kind": "infer",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": mode,
        "policy_type": runner.policy_type,
        "task": resolved_task,
        "checkpoint": str(ckpt_path),
        "dataset": str(ds_root),
        "device": str(runner.device),
        "seed": seed,
        "fps": control_fps,
        "chunk_size": runner.chunk_size,
        "n_action_steps": runner.n_action_steps,
        "temporal_ensemble_coeff": getattr(runner.policy.config, "temporal_ensemble_coeff", None),
        "safety": {
            "speed_mode": safety.speed_mode,
            "speed": safety.speed,
            "joint_step_rad": safety.joint_step_rad,
            "gripper_interval_s": safety.gripper_interval_s,
            "gripper_throttle_step_m": safety.gripper_throttle_step_m,
        },
        "limits": [
            {"name": name, "low": lo, "high": hi}
            for name, (lo, hi) in zip(ARM_NAMES, limits, strict=True)
        ],
        "episodes": episode_results,
        "success_rate": success_rate,
        "stop_reason": episode_results[-1]["stop_reason"] if episode_results else None,
        "run_dir": str(out_dir),
    }
    (out_dir / "infer_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    eval_metrics = {
        "schema_version": 1,
        "episodes": len(episode_results),
        "labeled_episodes": len(labeled),
        "successes": successes,
        "success_rate": success_rate,
        "failure_modes": failure_counts,
        "dataset": str(ds_root),
        "checkpoint": str(ckpt_path),
        "layout": layout,
        "operator": operator,
        "git_commit": _git_commit(repo_root),
    }
    (out_dir / "metrics.json").write_text(
        json.dumps(eval_metrics, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary["metrics_path"] = str(out_dir / "metrics.json")
    if interrupted:
        raise KeyboardInterrupt
    return summary
