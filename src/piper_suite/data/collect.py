"""Read-only single-CAN collection, quality telemetry tracking, and promotion."""

from __future__ import annotations

import concurrent.futures
import json
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from lerobot.datasets.lerobot_dataset import LeRobotDataset

from piper_suite.config.machine import MachineConfig
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.camera import (
    CameraFrame,
    CameraPreview,
    OpenCVCamera,
    ThreadedCameraGrabber,
    check_camera_skew,
    read_cameras_parallel,
    warmup_cameras,
)
from piper_suite.hardware.can import PiperConnection, RawArmFrame
from piper_suite.specs import (
    ACTION_KEY,
    ARM_NAMES,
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


@dataclass
class QualityTracker:
    """Accumulates per-episode and dataset-wide telemetry written to ``meta/piper_quality.json``."""

    _episode_buf: list[SynchronizedSample] = field(default_factory=list)
    episodes: list[dict] = field(default_factory=list)

    def record_sample(self, sample: SynchronizedSample) -> None:
        self._episode_buf.append(sample)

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
            vcodec="h264",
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


def append_episode_annotation(
    root: Path,
    episode_index: int,
    *,
    goal_region: str,
    layout_id: str,
    task: str,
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
    row = {
        "episode_index": int(episode_index),
        "goal_region": goal_region,
        "layout_id": layout_id,
        "task": task,
        "success": bool(success),
    }
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def promote_dataset(
    source_root: Path | str,
    data_dir: Path | str,
    *,
    expect_episodes: int | None = None,
    task_override: str | None = None,
    name_override: str | None = None,
    dry_run: bool = False,
) -> Path:
    """Validate a staged dataset and move it into ``data_dir/<task>/<name>``."""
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
    task = str(task_override or spec.get("task") or "").strip()
    if not task:
        raise ValidationError(f"无法确定任务名（{spec_path} 缺少 task）")

    target_name = name_override or src.name
    target = archive_root / task / target_name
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


def record_session(
    machine: MachineConfig,
    *,
    root: Path,
    repo_id: str,
    task: str,
    layout_id: str,
    goal_sequence: list[str],
    fps: int,
    episode_seconds: float,
    preview: bool = False,
    dry_run: bool = False,
    use_grabber: bool | None = None,
    connection_factory: Callable[[str], PiperConnection] = PiperConnection,
    camera_factory: Callable = OpenCVCamera.from_config,
    writer_factory: Callable[..., EpisodeWriter] = EpisodeWriter.create,
    wait_ready_fn: Callable[[int, int, str], None] | None = None,
    confirm_save_fn: Callable[[], str] | None = None,
    clock: Callable[[], float] = time.time,
    mono: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Record a read-only demonstration dataset session with injectable I/O hooks."""
    episodes = len(goal_sequence)
    plan = {
        "can": machine.can_interface,
        "root": str(root),
        "repo_id": repo_id,
        "episodes": episodes,
        "goal_sequence": list(goal_sequence),
        "task": task,
        "layout_id": layout_id,
        "episode_seconds": float(episode_seconds),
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
        "read_only_can": True,
    }
    if dry_run:
        return {"dry_run": True, **plan}
    if root.exists():
        raise ValidationError(f"输出目录已存在：{root}")

    if wait_ready_fn is None:
        def wait_ready_fn(ep_idx: int, total: int, goal: str) -> None:
            input(f"\nEpisode {ep_idx + 1}/{total}, target={goal}. 复位后按回车开始采集: ")

    if confirm_save_fn is None:
        def confirm_save_fn() -> str:
            return input("保存本集? [s]ave / [r]edo / [q]uit: ").strip().lower()

    conn = connection_factory(machine.can_interface)
    cameras: dict[str, OpenCVCamera] = {}
    grabbers: dict[str, ThreadedCameraGrabber] = {}
    enable_grabber = (
        (camera_factory is OpenCVCamera.from_config)
        if use_grabber is None
        else bool(use_grabber)
    )
    preview_win = CameraPreview() if preview else None
    sync = SampleSynchronizer(require_action_streams=False)
    writer: EpisodeWriter | None = None
    accepted = 0
    try:
        cameras["external"] = camera_factory(machine.external_camera)
        cameras["wrist"] = camera_factory(machine.wrist_camera)
        conn.connect()
        conn.wait_fresh(timeout_s=10.0, min_hz=1.0, clock=clock, mono=mono, sleep=sleep)

        writer = writer_factory(
            repo_id=repo_id,
            root=root,
            fps=fps,
            external_shape=(machine.external_camera.height, machine.external_camera.width),
            wrist_shape=(machine.wrist_camera.height, machine.wrist_camera.width),
            use_videos=True,
        )
        write_collection_spec(root, plan)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            if enable_grabber:
                # Flush cold-start frames then keep draining V4L2 buffers in background threads
                # so waiting for user input never accumulates stale frames across cameras.
                warmup_cameras(cameras, pool, rounds=2)
                for name, cam in cameras.items():
                    cam_fps = (
                        machine.external_camera.fps
                        if name == "external"
                        else machine.wrist_camera.fps
                    )
                    grabber = ThreadedCameraGrabber(name, cam, fps=cam_fps, mono=mono)
                    grabber.start()
                    grabbers[name] = grabber

            def read_sample() -> SynchronizedSample:
                if grabbers:
                    frames = {
                        name: grabber.latest(timeout_s=1.0, max_stale_s=0.5)
                        for name, grabber in grabbers.items()
                    }
                else:
                    frames = read_cameras_parallel(cameras, pool)
                arm = conn.read_frame()
                sample = sync.build(arm, frames, host_timestamp=clock())
                if preview_win is not None:
                    preview_win.show(frames)
                return sample

            while accepted < episodes:
                goal = goal_sequence[accepted]
                wait_ready_fn(accepted, episodes, goal)
                try:
                    capture_frames(
                        writer,
                        read_sample,
                        task=task,
                        frame_count=round(episode_seconds * fps),
                        fps=fps,
                        mono=mono,
                        sleep=sleep,
                    )
                except KeyboardInterrupt:
                    writer.discard_episode()
                    break

                decision = confirm_save_fn()
                if decision in {"s", "save", ""}:
                    writer.save_episode()
                    append_episode_annotation(
                        root,
                        accepted,
                        goal_region=goal,
                        layout_id=layout_id,
                        task=task,
                    )
                    accepted += 1
                else:
                    writer.discard_episode()
                    if decision in {"q", "quit"}:
                        break
        writer.finalize()
    finally:
        if preview_win is not None:
            preview_win.close()
        for grabber in grabbers.values():
            grabber.close()
        for cam in cameras.values():
            cam.close()
        conn.disconnect()

    return {
        "dry_run": False,
        "root": str(root),
        "accepted": accepted,
        "requested": episodes,
    }
