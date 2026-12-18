"""Open-loop dataset action replay through PiperFollower safety guards."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq

from piper_suite.adapter.robot import PiperFollower
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.safety import envelope_from_stats, intersect_limits
from piper_suite.pipeline.recorder import AsyncVideoAndLogRecorder
from piper_suite.specs import ACTION_KEY, ARM_NAMES, NUM_JOINTS, STATE_KEY


@dataclass(frozen=True)
class ReplayEpisodeData:
    """Loaded episode actions, reference states, and dataset FPS."""

    fps: float
    actions: np.ndarray
    reference_states: np.ndarray


def load_replay_episode(dataset_root: Path | str, episode: int) -> ReplayEpisodeData:
    """Load target ``action`` and reference ``observation.state`` for one episode."""
    root = Path(dataset_root)
    info_path = root / "meta" / "info.json"
    if not info_path.is_file():
        raise ValidationError(f"缺少 meta/info.json：{info_path}")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    fps = float(info.get("fps") or 0)
    if fps <= 0:
        raise ValidationError(f"meta/info.json 中的 fps 无效：{fps}")

    parquet_files = sorted((root / "data").glob("chunk-*/*.parquet"))
    if not parquet_files:
        raise ValidationError(f"缺少 data/chunk-*/*.parquet：{root}")

    rows_action: list[list[float]] = []
    rows_state: list[list[float]] = []
    rows_frame: list[int] = []

    for path in parquet_files:
        table = pq.read_table(path, columns=[ACTION_KEY, STATE_KEY, "episode_index", "frame_index"])
        for act, state, ep, frame_idx in zip(
            table.column(ACTION_KEY).to_pylist(),
            table.column(STATE_KEY).to_pylist(),
            table.column("episode_index").to_pylist(),
            table.column("frame_index").to_pylist(),
            strict=True,
        ):
            if int(ep) == episode:
                rows_action.append([float(v) for v in act])
                rows_state.append([float(v) for v in state])
                rows_frame.append(int(frame_idx))

    if not rows_action:
        raise ValidationError(f"数据集中未找到 episode={episode}：{root}")

    order = np.argsort(rows_frame)
    return ReplayEpisodeData(
        fps=fps,
        actions=np.asarray(rows_action, dtype=np.float64)[order],
        reference_states=np.asarray(rows_state, dtype=np.float64)[order],
    )


def load_replay_limits(dataset_root: Path | str) -> list[tuple[float, float]]:
    """Compute safety limits from dataset ``stats.json`` intersected with mechanical limits."""
    stats_path = Path(dataset_root) / "meta" / "stats.json"
    if not stats_path.is_file():
        raise ValidationError(f"缺少 meta/stats.json：{stats_path}")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    return intersect_limits(envelope_from_stats(stats))


def _make_replay_dir(parent: Path, dataset_name: str, episode: int) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = parent / f"{stamp}_replay_{dataset_name}_ep{episode}"
    seq = 1
    while out.exists():
        seq += 1
        out = parent / f"{stamp}_replay_{dataset_name}_ep{episode}_{seq}"
    out.mkdir(parents=True, exist_ok=False)
    return out


def run_replay(
    robot: PiperFollower,
    dataset_root: Path | str,
    *,
    episode: int = 0,
    fps_override: float | None = None,
    max_start_delta_deg: float = 15.0,
    run_dir: Path | None = None,
    captures_dir: Path | str = "captures",
    record_video: bool = False,
    dry_run: bool = False,
    mono: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Execute open-loop dataset trajectory replay via ``PiperFollower``."""
    root = Path(dataset_root).expanduser().resolve()
    ep_data = load_replay_episode(root, episode)
    limits = load_replay_limits(root)
    fps = float(fps_override) if fps_override is not None else ep_data.fps
    if fps <= 0:
        raise ValidationError(f"控制频率 fps 必须大于 0，当前为 {fps}")

    robot.config.safety.limits = limits
    robot.config.safety.control_fps = fps

    if dry_run:
        return {
            "dry_run": True,
            "dataset": str(root),
            "episode": episode,
            "steps": len(ep_data.actions),
            "fps": fps,
            "limits": [
                {"name": name, "low": lo, "high": hi}
                for name, (lo, hi) in zip(ARM_NAMES, limits, strict=True)
            ],
        }

    if not robot.config.execute:
        raise ValidationError("回放必须以 execute=True 连接 PiperFollower")

    out_dir = run_dir or _make_replay_dir(Path(captures_dir), root.name, episode)
    out_dir.mkdir(parents=True, exist_ok=True)

    recorder = AsyncVideoAndLogRecorder(
        jsonl_path=out_dir / "replay.jsonl",
        video_path=(out_dir / f"replay_ep{episode}.mp4") if record_video else None,
        video_fps=fps,
    )

    started_connected = robot.is_connected
    if not started_connected:
        robot.connect()

    errors_abs: list[np.ndarray] = []
    late_steps = 0
    clip_steps = 0
    steps = 0
    stop_reason = "done"
    period = 1.0 / fps
    started_wall = mono()

    try:
        initial = robot.get_observation_bundle()
        start_deltas_deg = [
            abs(math.degrees(float(initial.state[i]) - float(ep_data.reference_states[0][i])))
            for i in range(NUM_JOINTS)
        ]
        max_start_delta = max(start_deltas_deg)
        if max_start_delta > max_start_delta_deg:
            raise ValidationError(
                f"起播姿态偏差过大（{max_start_delta:.1f}° > {max_start_delta_deg:g}°），"
                "请先使用 pose goto 复位至数据集首帧附近"
            )

        next_tick = mono()
        for idx, target in enumerate(ep_data.actions):
            delay = next_tick - mono()
            if delay > 0:
                sleep(delay)

            bundle = robot.get_observation_bundle()
            cmd_res = robot.send_vector_action(
                target.tolist(),
                now_s=bundle.host_time_s,
                current_state=bundle.state,
            )
            if cmd_res.limit_hits or cmd_res.step_hits:
                clip_steps += 1

            err = np.abs(bundle.state - np.asarray(cmd_res.command, dtype=np.float64))
            errors_abs.append(err)

            recorder.submit(
                {
                    "episode": episode,
                    "i": idx,
                    "t": round(bundle.host_time_s, 6),
                    "ep_s": round(idx / fps, 4),
                    "state": [round(float(v), 4) for v in bundle.state],
                    "action": [round(float(v), 4) for v in target],
                    "cmd": [round(float(v), 4) for v in cmd_res.command],
                    "abs_err": [round(float(v), 4) for v in err],
                    "speed": cmd_res.speed_pct,
                    "gripper_sent": cmd_res.gripper_sent,
                },
                frames=bundle.camera_frames if record_video else None,
            )
            steps += 1
            next_tick += period
            now_mono = mono()
            if next_tick < now_mono:
                late_steps += int((now_mono - next_tick) / period) + 1
                next_tick = now_mono + period

    except KeyboardInterrupt:
        stop_reason = "interrupt"
        raise
    except (RuntimeFailure, ValidationError):
        stop_reason = "error"
        raise
    finally:
        recorder.close()
        if not started_connected and robot.is_connected:
            robot.disconnect()
        if steps > 0:
            wall_s = mono() - started_wall
            err_mat = np.stack(errors_abs) if errors_abs else np.zeros((1, 7), dtype=np.float64)
            safety = robot.config.safety
            metrics = {
                "schema_version": 1,
                "kind": "replay",
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "dataset": str(root),
                "episode": episode,
                "fps": fps,
                "steps": steps,
                "expected_steps": len(ep_data.actions),
                "duration_s": round(steps / fps, 3),
                "wall_s": round(wall_s, 3),
                "ach_fps": round(steps / wall_s, 2) if wall_s > 0 else 0.0,
                "late_steps": late_steps,
                "clip_steps": clip_steps,
                "stop_reason": stop_reason,
                "safety": {
                    "speed_mode": safety.speed_mode,
                    "speed": safety.speed,
                    "joint_step_rad": safety.joint_step_rad,
                    "gripper_interval_s": safety.gripper_interval_s,
                    "gripper_throttle_step_m": safety.gripper_throttle_step_m,
                },
                "tracking_error": {
                    "joint_mae_rad": [round(float(v), 5) for v in err_mat[:, :6].mean(axis=0)],
                    "joint_max_rad": [round(float(v), 5) for v in err_mat[:, :6].max(axis=0)],
                    "gripper_mae_m": round(float(err_mat[:, 6].mean()), 5),
                    "gripper_max_m": round(float(err_mat[:, 6].max()), 5),
                },
                "run_dir": str(out_dir),
            }
            metrics_path = out_dir / "replay_metrics.json"
            metrics_path.write_text(
                json.dumps(metrics, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            metrics["metrics_path"] = str(metrics_path)

    return metrics
