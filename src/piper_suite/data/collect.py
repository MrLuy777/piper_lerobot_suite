"""Read-only single-CAN collection, quality telemetry tracking, and promotion."""

from __future__ import annotations

import concurrent.futures
import contextlib
import importlib.util
import json
import os
import re
import shutil
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from lerobot.datasets.lerobot_dataset import LeRobotDataset

from piper_suite.config.machine import MachineConfig
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.camera import (
    CameraFrame,
    LivePreview,
    OpenCVCamera,
    check_camera_skew,
    display_available,
)
from piper_suite.hardware.can import PiperConnection, RawArmFrame
from piper_suite.specs import (
    ACTION_KEY,
    ARM_NAMES,
    CAMERA_NAMES,
    IMAGE_EXTERNAL_KEY,
    IMAGE_WRIST_KEY,
    STATE_KEY,
    VALID_GOAL_REGIONS,
    build_dataset_features,
    raw_arm_to_si,
)


@dataclass(frozen=True)
class SynchronizedSample:
    """Synchronized frame carrying standard 3-way policy data plus quality telemetry."""

    state: np.ndarray
    action: np.ndarray
    images: dict[str, np.ndarray]
    stream_age_s: np.ndarray
    camera_age_s: np.ndarray
    stream_hz: np.ndarray
    camera_skew_s: float
    host_timestamp: float


class SampleSynchronizer:
    """Validate freshness and cross-sensor alignment before writing a sample."""

    def __init__(
        self,
        max_stream_age_s: float = 0.2,
        max_camera_skew_s: float = 0.08,
        *,
        require_action_streams: bool = True,
    ) -> None:
        self.max_stream_age_s = max_stream_age_s
        self.max_camera_skew_s = max_camera_skew_s
        self.require_action_streams = require_action_streams

    def build(
        self,
        arm: RawArmFrame,
        cameras: dict[str, CameraFrame],
        host_timestamp: float,
    ) -> SynchronizedSample:
        action_joints = arm.action_joints
        action_joint_ts = arm.action_joint_timestamp
        if action_joint_ts <= 0 and not self.require_action_streams:
            # Before the leader arm moves, piper_sdk holds zeros; mirror follower pose instead.
            action_joints = arm.state_joints
            action_joint_ts = arm.state_joint_timestamp

        action_gripper = arm.action_gripper
        action_gripper_ts = arm.action_gripper_timestamp
        if action_gripper_ts <= 0 and not self.require_action_streams:
            action_gripper = arm.state_gripper
            action_gripper_ts = arm.state_gripper_timestamp

        stream_timestamps = np.asarray(
            [
                arm.state_joint_timestamp,
                arm.state_gripper_timestamp,
                action_joint_ts,
                action_gripper_ts,
            ],
            dtype=np.float64,
        )
        stream_names = ("state_joints", "state_gripper", "action_joints", "action_gripper")
        stream_ages = host_timestamp - stream_timestamps
        for name, timestamp, age in zip(stream_names, stream_timestamps, stream_ages, strict=True):
            if timestamp <= 0:
                raise RuntimeFailure(f"missing stream: {name}")
            if name.startswith("state_") and age > self.max_stream_age_s:
                raise RuntimeFailure(f"stale stream: {name} (age={age:.3f}s)")
            if age < -0.05:
                raise RuntimeFailure(f"stream timestamp is in the future: {name} ({age:.3f}s)")

        if "external" not in cameras or "wrist" not in cameras:
            raise RuntimeFailure("requires both 'external' and 'wrist' camera frames")
        skew = check_camera_skew(cameras, max_skew_s=self.max_camera_skew_s)

        return SynchronizedSample(
            state=raw_arm_to_si(arm.state_joints, arm.state_gripper),
            action=raw_arm_to_si(action_joints, action_gripper),
            images={name: frame.image for name, frame in cameras.items()},
            stream_age_s=np.asarray(stream_ages, dtype=np.float32),
            camera_age_s=np.asarray(
                [host_timestamp - cameras["external"].timestamp, host_timestamp - cameras["wrist"].timestamp],
                dtype=np.float32,
            ),
            stream_hz=np.asarray(
                [
                    arm.state_joint_hz,
                    arm.state_gripper_hz,
                    arm.action_joint_hz,
                    arm.action_gripper_hz,
                ],
                dtype=np.float32,
            ),
            camera_skew_s=skew,
            host_timestamp=float(host_timestamp),
        )


def probe_snapshot(
    arm: RawArmFrame,
    cameras: dict[str, CameraFrame],
    host_timestamp: float,
    *,
    synchronizer: SampleSynchronizer | None = None,
) -> dict:
    """Evaluate a single CAN + dual-camera probe snapshot."""
    sync = synchronizer or SampleSynchronizer()
    stream_names = ("follower_joints", "follower_gripper", "leader_joints", "leader_gripper")
    stream_hz = dict(
        zip(
            stream_names,
            [
                arm.state_joint_hz,
                arm.state_gripper_hz,
                arm.action_joint_hz,
                arm.action_gripper_hz,
            ],
            strict=True,
        )
    )
    try:
        sample = sync.build(arm, cameras, host_timestamp)
        valid = all(value > 0 for value in stream_hz.values())
        error = None if valid else "one or more CAN streams report 0 Hz"
        stream_age = dict(zip(stream_names, sample.stream_age_s.tolist(), strict=True))
    except RuntimeFailure as exc:
        valid = False
        error = str(exc)
        stream_age = {}
    return {
        "valid": valid,
        "error": error,
        "stream_hz": stream_hz,
        "stream_age_s": stream_age,
        "camera_shapes": {name: list(frame.image.shape) for name, frame in cameras.items()},
        "camera_timestamps": {name: frame.timestamp for name, frame in cameras.items()},
    }


def bundle_to_sample(bundle) -> SynchronizedSample:
    """Convert a follower ``ObservationBundle`` into quality telemetry (leader fallback aware)."""
    from piper_suite.adapter.teleop import resolve_action

    arm = bundle.arm_frame
    resolved = resolve_action(arm)
    host = bundle.host_time_s
    frames = bundle.camera_frames
    return SynchronizedSample(
        state=bundle.state,
        action=np.asarray(resolved.action, dtype=np.float32),
        images={name: frame.image for name, frame in frames.items()},
        stream_age_s=np.asarray(
            [
                host - arm.state_joint_timestamp,
                host - arm.state_gripper_timestamp,
                host - resolved.joint_timestamp,
                host - resolved.gripper_timestamp,
            ],
            dtype=np.float32,
        ),
        camera_age_s=np.asarray(
            [host - frames[name].timestamp for name in ("external", "wrist")],
            dtype=np.float32,
        ),
        stream_hz=np.asarray(
            [
                arm.state_joint_hz,
                arm.state_gripper_hz,
                resolved.joint_hz,
                resolved.gripper_hz,
            ],
            dtype=np.float32,
        ),
        camera_skew_s=bundle.camera_skew_s,
        host_timestamp=float(host),
    )


@dataclass
class QualityTracker:
    """Accumulates per-episode and dataset-wide telemetry written to ``meta/piper_quality.json``."""

    _episode_buf: list[SynchronizedSample] = field(default_factory=list)
    episodes: list[dict] = field(default_factory=list)

    def record_sample(self, sample: SynchronizedSample) -> None:
        self._episode_buf.append(sample)

    def record_bundle(self, bundle) -> None:
        """Record telemetry from a ``PiperFollower`` observation bundle."""
        self._episode_buf.append(bundle_to_sample(bundle))

    @property
    def buffered_frames(self) -> int:
        return len(self._episode_buf)

    def discard_episode(self) -> None:
        self._episode_buf.clear()

    def commit_episode(self, episode_index: int) -> dict:
        if not self._episode_buf:
            summary = {
                "episode_index": episode_index,
                "frames": 0,
                "max_state_age_s": 0.0,
                "max_action_hold_age_s": 0.0,
                "max_camera_age_s": 0.0,
                "max_camera_skew_s": 0.0,
                "min_state_hz": 0.0,
                "max_action_hz": 0.0,
            }
        else:
            stream_ages = np.stack([s.stream_age_s for s in self._episode_buf])
            camera_ages = np.stack([s.camera_age_s for s in self._episode_buf])
            stream_hz = np.stack([s.stream_hz for s in self._episode_buf])
            skews = [s.camera_skew_s for s in self._episode_buf]
            summary = {
                "episode_index": episode_index,
                "frames": len(self._episode_buf),
                "max_state_age_s": round(float(np.max(stream_ages[:, :2])), 5),
                "max_action_hold_age_s": round(float(np.max(stream_ages[:, 2:])), 5),
                "max_camera_age_s": round(float(np.max(camera_ages)), 5),
                "max_camera_skew_s": round(float(max(skews)), 5),
                "min_state_hz": round(float(np.min(stream_hz[:, :2])), 2),
                "max_action_hz": round(float(np.max(stream_hz[:, 2:])), 2),
            }
        self.episodes.append(summary)
        self._episode_buf.clear()
        return summary

    def summary(self) -> dict:
        if not self.episodes:
            return {
                "total_episodes": 0,
                "total_frames": 0,
                "max_state_age_s": 0.0,
                "max_camera_age_s": 0.0,
                "max_camera_skew_s": 0.0,
                "min_state_hz": 0.0,
                "max_action_hz": 0.0,
                "episodes": [],
            }
        return {
            "total_episodes": len(self.episodes),
            "total_frames": sum(ep["frames"] for ep in self.episodes),
            "max_state_age_s": max(ep["max_state_age_s"] for ep in self.episodes),
            "max_camera_age_s": max(ep["max_camera_age_s"] for ep in self.episodes),
            "max_camera_skew_s": max(ep["max_camera_skew_s"] for ep in self.episodes),
            "min_state_hz": min(ep["min_state_hz"] for ep in self.episodes),
            "max_action_hz": max(ep["max_action_hz"] for ep in self.episodes),
            "episodes": list(self.episodes),
        }


class EpisodeWriter:
    """LeRobot v3.0 dataset writer enforcing the standard 3-way schema (ADR-03)."""

    def __init__(self, dataset: LeRobotDataset, root: Path) -> None:
        self.dataset = dataset
        self.root = Path(root)
        self.quality = QualityTracker()
        self._saved_episodes = 0

    @classmethod
    def create(
        cls,
        repo_id: str,
        root: str | Path,
        fps: int,
        external_shape: tuple[int, int] = (480, 640),
        wrist_shape: tuple[int, int] | None = None,
        *,
        use_videos: bool = True,
    ) -> EpisodeWriter:
        root_path = Path(root)
        features = build_dataset_features(
            external_shape,
            wrist_shape,
            use_videos=use_videos,
        )
        dataset = LeRobotDataset.create(
            repo_id=repo_id,
            root=root_path,
            fps=fps,
            features=features,
            robot_type="piper",
            use_videos=use_videos,
            image_writer_threads=4,
        )
        return cls(dataset, root_path)

    def add(self, sample: SynchronizedSample, *, task: str) -> None:
        self.dataset.add_frame(
            {
                STATE_KEY: sample.state,
                ACTION_KEY: sample.action,
                IMAGE_EXTERNAL_KEY: sample.images["external"],
                IMAGE_WRIST_KEY: sample.images["wrist"],
                "task": task,
            }
        )
        self.quality.record_sample(sample)

    def save_episode(self) -> dict:
        self.dataset.save_episode(parallel_encoding=False)
        summary = self.quality.commit_episode(self._saved_episodes)
        self._saved_episodes += 1
        return summary

    def discard_episode(self) -> None:
        self.dataset.clear_episode_buffer(delete_images=True)
        self.quality.discard_episode()

    def write_quality_report(self) -> Path:
        meta_dir = self.root / "meta"
        meta_dir.mkdir(parents=True, exist_ok=True)
        out = meta_dir / "piper_quality.json"
        out.write_text(
            json.dumps(self.quality.summary(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return out

    def finalize(self) -> None:
        self.write_quality_report()
        self.dataset.finalize()


def capture_frames(
    writer: EpisodeWriter,
    sample_reader: Callable[[], SynchronizedSample],
    *,
    task: str,
    frame_count: int,
    fps: int,
    mono: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Capture ``frame_count`` paced samples at ``fps`` and append to ``writer``."""
    period = 1.0 / max(int(fps), 1)
    next_tick = mono()
    for _ in range(frame_count):
        delay = next_tick - mono()
        if delay > 0:
            sleep(delay)
        sample = sample_reader()
        writer.add(sample, task=task)
        next_tick += period


def write_collection_spec(root: Path, plan: dict) -> Path:
    """Write ``meta/piper_collection.json`` describing task, layout, and units."""
    meta_dir = Path(root) / "meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    spec = {
        **plan,
        "schema_contract": "standard_3_way",
        "state": {
            "order": list(ARM_NAMES),
            "units": ["rad", "rad", "rad", "rad", "rad", "rad", "m"],
            "source": "follower feedback",
        },
        "action": {
            "order": list(ARM_NAMES),
            "units": ["rad", "rad", "rad", "rad", "rad", "rad", "m"],
            "source": "leader control frames",
        },
    }
    path = meta_dir / "piper_collection.json"
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


DATA_TASK_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def resolve_data_task_name(task: str, data_task_name: str | None = None) -> str:
    """Resolve and validate the filesystem-safe archive short name ``data_task_name``."""
    cleaned_task = str(task or "").strip()
    if not cleaned_task:
        raise ValidationError("--task 不能为空")

    if data_task_name is not None:
        cleaned_name = str(data_task_name).strip()
        if not cleaned_name or not DATA_TASK_NAME_RE.match(cleaned_name):
            raise ValidationError(
                f"data_task_name 只允许字母、数字、下划线、点与连字符：{data_task_name!r}"
            )
        return cleaned_name

    if DATA_TASK_NAME_RE.match(cleaned_task):
        return cleaned_task

    raise ValidationError(
        "当 --task 包含空格或特殊字符时，必须通过 --data-task-name 指定归档短名（仅允许字母、数字、下划线、点与连字符）"
    )


def append_episode_annotation(
    root: Path,
    episode_index: int,
    *,
    goal_region: str,
    layout_id: str,
    task: str,
    data_task_name: str | None = None,
    success: bool = True,
) -> Path:
    """Append one episode record to ``meta/piper_episodes.jsonl``."""
    if goal_region not in VALID_GOAL_REGIONS:
        raise ValidationError(
            f"goal_region 必须是 {sorted(VALID_GOAL_REGIONS)}，当前为 {goal_region!r}"
        )
    meta_dir = Path(root) / "meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    path = meta_dir / "piper_episodes.jsonl"
    row: dict[str, Any] = {
        "episode_index": int(episode_index),
        "goal_region": goal_region,
        "layout_id": layout_id,
        "task": task,
        "success": bool(success),
    }
    if data_task_name is not None:
        row["data_task_name"] = data_task_name
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def promote_dataset(
    source_root: Path | str,
    data_dir: Path | str,
    *,
    expect_episodes: int | None = None,
    data_task_name_override: str | None = None,
    task_override: str | None = None,
    name_override: str | None = None,
    dry_run: bool = False,
) -> Path:
    """Validate a staged dataset and move it into ``data_dir/<data_task_name>/<name>``."""
    from piper_suite.data.validate import validate_dataset

    src = Path(source_root).expanduser().resolve()
    archive_root = Path(data_dir).expanduser().resolve()
    if not src.is_dir():
        raise ValidationError(f"数据集根不存在或不是目录：{src}")
    if src.is_relative_to(archive_root):
        raise ValidationError(f"该目录已经在归档目录下：{src}")

    report = validate_dataset(src, expect_episodes=expect_episodes)
    if not report.ok:
        raise ValidationError("归档前校验未通过：" + "；".join(report.issues))

    spec_path = src / "meta" / "piper_collection.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    raw_dir_name = (
        data_task_name_override
        or task_override
        or spec.get("data_task_name")
        or spec.get("task")
        or ""
    )
    data_task_name = str(raw_dir_name).strip()
    if not data_task_name:
        raise ValidationError(f"无法确定归档短名（{spec_path} 缺少 data_task_name/task）")
    if not DATA_TASK_NAME_RE.match(data_task_name):
        raise ValidationError(
            f"归档短名只允许字母、数字、下划线、点与连字符：{data_task_name!r}（请传 --data-task-name 指定）"
        )

    target_name = name_override or src.name
    target = archive_root / data_task_name / target_name
    if target.exists() or target.is_symlink():
        raise ValidationError(f"归档目标已存在，拒绝覆盖：{target}")

    if dry_run:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(target))
    return target


def run_probe(
    machine: MachineConfig,
    *,
    duration_s: float = 5.0,
    fps: int = 10,
    connection_factory: Callable[[str], PiperConnection] = PiperConnection,
    camera_factory: Callable = OpenCVCamera.from_config,
    clock: Callable[[], float] = time.time,
    mono: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Run read-only CAN + dual-camera probe loop and return the summary report."""
    conn = connection_factory(machine.can_interface)
    cameras: dict[str, OpenCVCamera] = {}
    last_report: dict | None = None
    last_valid_report: dict | None = None
    valid_snapshots = 0
    sync = SampleSynchronizer()
    try:
        cameras["external"] = camera_factory(machine.external_camera)
        cameras["wrist"] = camera_factory(machine.wrist_camera)
        conn.connect()
        deadline = mono() + max(float(duration_s), 0.0)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            while mono() < deadline:
                futs = {name: pool.submit(cam.read) for name, cam in cameras.items()}
                arm = conn.read_frame()
                frames = {name: fut.result() for name, fut in futs.items()}
                last_report = probe_snapshot(arm, frames, clock(), synchronizer=sync)
                if last_report["valid"]:
                    valid_snapshots += 1
                    last_valid_report = last_report
                sleep(1.0 / max(int(fps), 1))
    finally:
        for cam in cameras.values():
            cam.close()
        conn.disconnect()

    report = (
        last_valid_report
        or last_report
        or {"valid": False, "error": "probe duration produced no samples"}
    )
    report["valid_snapshots"] = valid_snapshots
    return report


def _format_log(text: str) -> str:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    return f"[{stamp}] {text}"


def _log(text: str) -> None:
    print(_format_log(text), flush=True)


def record_session(
    machine: MachineConfig,
    *,
    root: Path,
    repo_id: str,
    task: str,
    data_task_name: str | None = None,
    layout_id: str,
    goal_sequence: list[str],
    fps: int,
    episode_seconds: float,
    reset_seconds: float = 0.0,
    confirm_episodes: bool | None = None,
    preview: bool = False,
    display_data: bool | None = None,
    dry_run: bool = False,
    config_source_path: Path | str | None = None,
    connection_factory: Callable[[str], PiperConnection] = PiperConnection,
    robot_factory: Callable | None = None,
    teleop_factory: Callable | None = None,
    dataset_factory: Callable[..., LeRobotDataset] | None = None,
    record_loop_fn: Callable | None = None,
    wait_ready_fn: Callable[[int, str], None] | None = None,
    confirm_save_fn: Callable[[int, str, int], str] | None = None,
    events: dict[str, bool] | None = None,
) -> dict:
    """Record a teleoperated dataset with LeRobot's own ``record_loop``.

    By default, waits for a global hotkey confirmation before starting each episode
    (``n`` to start, ``q`` to stop), listens during recording (``n`` to finish early,
    ``r`` to discard and re-record, ``q`` to stop), and waits again after each episode
    (``s`` to save, ``r`` to discard and re-record, ``q`` to discard and stop),
    streaming live camera frames to Rerun while waiting.
    """
    from piper_suite.adapter.robot import PiperFollower, PiperFollowerConfig
    from piper_suite.adapter.teleop import PiperLeader, PiperLeaderConfig

    episodes = len(goal_sequence)
    cleaned_task = str(task or "").strip()
    resolved_data_task_name = resolve_data_task_name(cleaned_task, data_task_name)
    plan = {
        "can": machine.can_interface,
        "root": str(root),
        "repo_id": repo_id,
        "episodes": episodes,
        "goal_sequence": list(goal_sequence),
        "task": cleaned_task,
        "data_task_name": resolved_data_task_name,
        "layout_id": layout_id,
        "episode_seconds": float(episode_seconds),
        "reset_seconds": float(reset_seconds),
        "fps": int(fps),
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
        "teleoperator": "piper_leader",
        "robot": "piper_follower(passive_follow)",
    }
    if config_source_path is not None:
        plan["config"] = str(Path(config_source_path).resolve())
        plan["record_config"] = str(root / "meta" / "record_config.yaml")
    if dry_run:
        return {"dry_run": True, **plan}
    if root.exists():
        raise ValidationError(f"输出目录已存在：{root}")

    if record_loop_fn is None:
        from lerobot.scripts.lerobot_record import record_loop as record_loop_fn
    if confirm_episodes is None:
        confirm_episodes = events is None

    conn = connection_factory(machine.can_interface)
    robot_cfg = PiperFollowerConfig.from_machine_config(machine, execute=False)
    robot_cfg.passive_follow = True
    robot = (robot_factory or (lambda cfg, c: PiperFollower(cfg, connection=c)))(robot_cfg, conn)
    teleop_cfg = PiperLeaderConfig(can_interface=machine.can_interface)
    teleop = (teleop_factory or (lambda cfg, c: PiperLeader(cfg, connection=c)))(teleop_cfg, conn)

    has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    if display_data is None:  # auto: on when GUI display and rerun-sdk are available
        has_rerun = importlib.util.find_spec("rerun") is not None
        display_data = has_display and has_rerun
        if not display_data:
            reason = (
                "未检测到可用显示器（DISPLAY/WAYLAND_DISPLAY 为空）"
                if not has_display
                else "未安装 rerun-sdk（可执行 uv sync）"
            )
            _log(f"[display] {reason}，跳过 LeRobot Rerun 可视化")
    elif display_data and not has_display:
        _log("[display] 警告：已请求 --display-data，但未检测到显示器（DISPLAY/WAYLAND_DISPLAY 为空）")

    if preview and not display_available():
        _log("[preview] 警告：已请求 --preview，但未检测到显示器（DISPLAY/WAYLAND_DISPLAY 为空或 OpenCV 无 GUI）")

    features = build_dataset_features(
        (machine.external_camera.height, machine.external_camera.width),
        (machine.wrist_camera.height, machine.wrist_camera.width),
        use_videos=True,
    )
    if dataset_factory is None:

        def dataset_factory(**kwargs) -> LeRobotDataset:
            return LeRobotDataset.create(
                kwargs["repo_id"],
                kwargs["fps"],
                features=kwargs["features"],
                root=kwargs["root"],
                robot_type="piper",
                use_videos=True,
                image_writer_threads=4 * len(CAMERA_NAMES),
            )

    from lerobot.processor import make_default_processors

    teleop_action_processor, robot_action_processor, robot_observation_processor = (
        make_default_processors()
    )

    quality = QualityTracker()
    armed = {"on": False}
    robot.telemetry_sink = lambda bundle: quality.record_bundle(bundle) if armed["on"] else None

    live_preview: LivePreview | None = None
    listener = None
    dataset: LeRobotDataset | None = None
    writer: EpisodeWriter | None = None
    accepted = 0
    visualization_on = False
    phase = {"mode": "idle"}

    def status(text: str) -> None:
        line = _format_log(text)
        print(line, flush=True)
        if live_preview is not None:
            live_preview.status = text
        if visualization_on:
            with contextlib.suppress(Exception):
                import rerun as rr

                rr.log("status", rr.TextLog(line))

    def _run_with_rerun_stream(fn: Callable[..., Any], *args: Any) -> Any:
        if not display_data:
            return fn(*args)
        from lerobot.utils.visualization_utils import log_visualization_data

        stop_pre_viz = threading.Event()
        viz_period = 1.0 / max(min(float(fps), 20.0), 5.0)

        def _stream() -> None:
            failures = 0
            while not stop_pre_viz.wait(viz_period):
                try:
                    log_visualization_data("rerun", observation=robot.get_observation())
                    failures = 0
                except Exception:  # noqa: BLE001
                    failures += 1
                    if failures >= 5:
                        break

        thread = threading.Thread(target=_stream, name="rerun-pre-preview", daemon=True)
        thread.start()
        try:
            return fn(*args)
        finally:
            stop_pre_viz.set()
            thread.join(timeout=2.0)

    def _wait_hotkey(mode: str) -> None:
        phase["mode"] = mode

        def _wait() -> None:
            while not events["exit_early"] and not events["stop_recording"]:
                time.sleep(0.03)

        try:
            _run_with_rerun_stream(_wait)
        finally:
            phase["mode"] = "idle"

    def _init_session_keys():
        from lerobot.utils.keyboard_input import (
            apply_recording_control,
            create_key_listener,
        )

        session_events = {
            "exit_early": False,
            "rerecord_episode": False,
            "stop_recording": False,
        }

        def on_key(name: str) -> None:
            key = name.lower()
            mode = phase["mode"]
            if mode == "wait_start":
                if key == "n":
                    session_events["exit_early"] = True
                elif key == "q":
                    apply_recording_control("esc", session_events)
            elif mode == "recording":
                if key == "n":
                    apply_recording_control("right", session_events)
                elif key == "r":
                    apply_recording_control("left", session_events)
                elif key == "q":
                    apply_recording_control("esc", session_events)
            elif mode == "confirm_save":
                if key == "s":
                    session_events["exit_early"] = True
                elif key == "r":
                    apply_recording_control("left", session_events)
                elif key == "q":
                    apply_recording_control("esc", session_events)

        key_listener = create_key_listener(
            on_key,
            controls_help="wait: n/q, rec: n/r/q, confirm: s/r/q",
        )
        return key_listener, session_events

    def loop(*, with_dataset: bool, seconds: float) -> None:
        record_loop_fn(
            robot=robot,
            events=events,
            fps=fps,
            teleop_action_processor=teleop_action_processor,
            robot_action_processor=robot_action_processor,
            robot_observation_processor=robot_observation_processor,
            dataset=dataset if with_dataset else None,
            teleop=teleop,
            control_time_s=seconds,
            single_task=cleaned_task,
            display_data=display_data,
        )

    try:
        conn.connect()
        robot.connect()
        teleop.connect()
        dataset = dataset_factory(repo_id=repo_id, fps=fps, root=root, features=features)
        writer = EpisodeWriter(dataset, root)
        writer.quality = quality
        write_collection_spec(root, plan)
        if config_source_path is not None:
            shutil.copy2(Path(config_source_path).resolve(), root / "meta" / "record_config.yaml")

        if preview and getattr(robot, "grabbers", None):
            live_preview = LivePreview(robot.grabbers, fps=30.0)
            live_preview.start()
        if display_data:
            from lerobot.utils.visualization_utils import (
                init_visualization,
                log_visualization_data,
            )

            bin_dir = str(Path(sys.executable).parent)
            path_parts = os.environ.get("PATH", "").split(os.pathsep)
            if bin_dir not in path_parts:
                os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"

            init_visualization("rerun", session_name="recording")
            visualization_on = True
            log_visualization_data("rerun", observation=robot.get_observation())

        if events is None:
            listener, events = _init_session_keys()

        while accepted < episodes and not events["stop_recording"]:
            goal = goal_sequence[accepted]
            events["exit_early"] = False
            events["rerecord_episode"] = False
            status(f"READY ep {accepted + 1}/{episodes} target={goal}  [n=开始  q=停止]")
            if wait_ready_fn is not None:
                _run_with_rerun_stream(wait_ready_fn, episodes, goal)
            elif confirm_episodes and listener is not None:
                _wait_hotkey("wait_start")

            if events["stop_recording"]:
                break

            events["exit_early"] = False
            events["rerecord_episode"] = False
            status(f"REC ep {accepted + 1}/{episodes} target={goal}  [n=结束  r=重录  q=停止]")
            quality.discard_episode()
            phase["mode"] = "recording"
            armed["on"] = True
            try:
                loop(with_dataset=True, seconds=episode_seconds)
            finally:
                armed["on"] = False
                phase["mode"] = "idle"

            if events["stop_recording"]:
                dataset.clear_episode_buffer()
                quality.discard_episode()
                break
            if events["rerecord_episode"]:
                status("重录本集")
                events["rerecord_episode"] = False
                events["exit_early"] = False
                dataset.clear_episode_buffer()
                quality.discard_episode()
                continue
            if quality.buffered_frames == 0:
                dataset.clear_episode_buffer()
                continue

            events["exit_early"] = False
            events["rerecord_episode"] = False
            if confirm_save_fn is not None:
                status(
                    f"CONFIRM ep {accepted + 1}/{episodes} target={goal} ({quality.buffered_frames} frames)"
                )
                decision = _run_with_rerun_stream(
                    confirm_save_fn, accepted + 1, goal, quality.buffered_frames
                )
            elif confirm_episodes and listener is not None:
                status(
                    f"CONFIRM ep {accepted + 1}/{episodes} target={goal} ({quality.buffered_frames} frames)  "
                    "[s=采用  r=重录  q=放弃并停止]"
                )
                _wait_hotkey("confirm_save")
                if events["stop_recording"]:
                    decision = "stop"
                elif events["rerecord_episode"]:
                    decision = "rerecord"
                else:
                    decision = "save"
            else:
                decision = "save"

            events["exit_early"] = False
            events["rerecord_episode"] = False
            if decision == "stop":
                dataset.clear_episode_buffer()
                quality.discard_episode()
                break
            if decision == "rerecord":
                status("重录本集")
                dataset.clear_episode_buffer()
                quality.discard_episode()
                continue
            if decision != "save":
                raise ValidationError(f"未知确认结果：{decision!r}（仅支持 save/rerecord/stop）")

            dataset.save_episode()
            writer._saved_episodes = accepted
            quality.commit_episode(accepted)
            append_episode_annotation(
                root,
                accepted,
                goal_region=goal,
                layout_id=layout_id,
                task=cleaned_task,
                data_task_name=resolved_data_task_name,
            )
            accepted += 1

            if reset_seconds > 0 and accepted < episodes and not events["stop_recording"]:
                next_goal = goal_sequence[accepted]
                status(f"RESET ({reset_seconds:g}s) next target={next_goal}  [n=跳过  q=停止]")
                phase["mode"] = "recording"
                try:
                    loop(with_dataset=False, seconds=reset_seconds)
                finally:
                    phase["mode"] = "idle"
    except KeyboardInterrupt:
        if dataset is not None:
            dataset.clear_episode_buffer()
    finally:
        armed["on"] = False
        if live_preview is not None:
            live_preview.close()
            if live_preview.error:
                _log(f"[preview] 实时预览异常退出：{live_preview.error}")
        if listener is not None:
            listener.stop()
        if visualization_on:
            from lerobot.utils.visualization_utils import shutdown_visualization

            shutdown_visualization("rerun")
        if writer is not None:
            writer.finalize()
        for device in (robot, teleop):
            try:
                if device.is_connected:
                    device.disconnect()
            except Exception as exc:  # noqa: BLE001
                _log(f"断开 {device} 时出错：{exc}")
        conn.disconnect()

    return {
        "dry_run": False,
        "root": str(root),
        "accepted": accepted,
        "requested": episodes,
    }
