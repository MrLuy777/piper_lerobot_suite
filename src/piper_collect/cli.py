"""Command line interface."""

import argparse
import concurrent.futures
import contextlib
import json
import time
from pathlib import Path

from .camera import CameraPreview, OpenCVCamera
from .core import CameraFrame, PiperReadOnlySource, RawArmFrame, SampleSynchronizer
from .dataset import EpisodeWriter, build_features


DEFAULT_EXTERNAL_CAMERA = (
    "/dev/v4l/by-id/usb-UGREEN_Camera_2K_UGREEN_Camera_2K_SN0001-video-index0"
)
DEFAULT_WRIST_CAMERA = "/dev/video5"


def probe_snapshot(
    arm: RawArmFrame,
    cameras: dict[str, CameraFrame],
    host_timestamp: float,
) -> dict:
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
        sample = SampleSynchronizer().build(arm, cameras, host_timestamp)
        valid = all(value > 0 for value in stream_hz.values())
        error = None if valid else "one or more CAN streams report 0 Hz"
        stream_age = dict(zip(stream_names, sample.stream_age_s.tolist(), strict=True))
    except RuntimeError as exception:
        valid = False
        error = str(exception)
        stream_age = {}
    return {
        "valid": valid,
        "error": error,
        "stream_hz": stream_hz,
        "stream_age_s": stream_age,
        "camera_shapes": {name: list(frame.image.shape) for name, frame in cameras.items()},
        "camera_timestamps": {name: frame.timestamp for name, frame in cameras.items()},
    }


def capture_frames(writer, sample_reader, task: str, frame_count: int, fps: int) -> None:
    for frame_index in range(frame_count):
        sample = sample_reader()
        writer.add(sample, task=task, episode_timestamp=frame_index / fps)


def _open_devices(args: argparse.Namespace):
    source = PiperReadOnlySource(args.can)
    cameras = {}
    try:
        cameras["external"] = OpenCVCamera(
            args.external_camera, args.width, args.height, args.camera_fps
        )
        cameras["wrist"] = OpenCVCamera(
            args.wrist_camera, args.width, args.height, args.camera_fps
        )
        source.connect()
    except Exception:
        for camera in cameras.values():
            camera.close()
        with contextlib.suppress(Exception):
            source.disconnect()
        raise
    return source, cameras


def _close_devices(source, cameras) -> None:
    for camera in cameras.values():
        camera.close()
    source.disconnect()


def _read_sample(source, cameras, executor, synchronizer, preview=None):
    futures = {name: executor.submit(camera.read) for name, camera in cameras.items()}
    frames = {name: future.result() for name, future in futures.items()}
    # The SDK continuously receives CAN feedback. Read its current snapshot after
    # camera I/O, then validate before GUI work can add unrelated display latency.
    arm = source.read()
    sample = synchronizer.build(arm, frames, host_timestamp=time.time())
    if preview is not None:
        preview.show(frames)
    return sample


def _wait_for_valid_sample(
    source, cameras, executor, synchronizer, preview=None, timeout_s: float = 60.0
):
    deadline = time.monotonic() + timeout_s
    last_error = "no frames received"
    while time.monotonic() < deadline:
        try:
            return _read_sample(source, cameras, executor, synchronizer, preview)
        except RuntimeError as error:
            last_error = str(error)
            time.sleep(0.05)
    raise RuntimeError(f"preflight failed after {timeout_s:.1f}s: {last_error}")


def _run_probe(args: argparse.Namespace) -> int:
    source, cameras = _open_devices(args)
    preview = CameraPreview() if args.preview else None
    last_report = None
    valid_snapshots = 0
    deadline = time.monotonic() + args.duration
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            while time.monotonic() < deadline:
                futures = {name: executor.submit(camera.read) for name, camera in cameras.items()}
                arm = source.read()
                frames = {name: future.result() for name, future in futures.items()}
                if preview is not None:
                    preview.show(frames)
                last_report = probe_snapshot(arm, frames, time.time())
                valid_snapshots += int(last_report["valid"])
                time.sleep(1.0 / args.fps)
    finally:
        if preview is not None:
            preview.close()
        _close_devices(source, cameras)
    report = last_report or {"valid": False, "error": "probe duration produced no samples"}
    report["valid_snapshots"] = valid_snapshots
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if valid_snapshots else 2


def _write_collection_spec(root: Path, plan: dict) -> None:
    metadata_dir = root / "meta"
    metadata_dir.mkdir(parents=True, exist_ok=True)
    spec = {
        **plan,
        "state": {"order": ["joint_1", "joint_2", "joint_3", "joint_4", "joint_5", "joint_6", "gripper"],
                  "units": ["rad", "rad", "rad", "rad", "rad", "rad", "m"],
                  "source": "follower feedback"},
        "action": {"order": ["joint_1", "joint_2", "joint_3", "joint_4", "joint_5", "joint_6", "gripper"],
                   "units": ["rad", "rad", "rad", "rad", "rad", "rad", "m"],
                   "source": "leader control frames"},
    }
    (metadata_dir / "piper_collection.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _append_episode_annotation(root: Path, episode_index: int, goal: str, plan: dict) -> None:
    annotation = {
        "episode_index": episode_index,
        "goal_region": goal,
        "layout_id": plan["layout_id"],
        "task": plan["task"],
        "success": True,
    }
    with (root / "meta" / "piper_episodes.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(annotation, ensure_ascii=False) + "\n")


def _run_record(args: argparse.Namespace, plan: dict) -> int:
    if args.root.exists():
        raise FileExistsError(f"dataset root already exists: {args.root}")
    source, cameras = _open_devices(args)
    preview = CameraPreview() if args.preview else None
    synchronizer = SampleSynchronizer()
    writer = None
    finalized = False
    accepted = 0
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            print("Waiting up to 60 seconds for CAN targets. Gently move leader joints AND gripper within the safe workspace; then reset the scene before Enter.", flush=True)
            _wait_for_valid_sample(source, cameras, executor, synchronizer, preview)
            writer = EpisodeWriter.create(
                repo_id=args.repo_id,
                root=args.root,
                fps=args.fps,
                features=build_features(args.height, args.width, use_videos=True),
                use_videos=True,
            )
            _write_collection_spec(args.root, plan)
            while accepted < args.episodes:
                goal = plan["goal_sequence"][accepted]
                input(f"\nEpisode {accepted + 1}/{args.episodes}, target={goal}. Reset scene, then press Enter to record: ")
                print("Checking camera/CAN synchronization; keep the scene still until Recording starts.")
                _wait_for_valid_sample(source, cameras, executor, synchronizer, preview)
                print("Recording starts now. Perform the demonstration.", flush=True)
                start = time.monotonic()
                next_frame_time = start

                def paced_sample_reader():
                    nonlocal next_frame_time
                    delay = next_frame_time - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                    sample = _read_sample(source, cameras, executor, synchronizer, preview)
                    next_frame_time += 1.0 / args.fps
                    return sample

                try:
                    capture_frames(
                        writer,
                        paced_sample_reader,
                        task=args.task,
                        frame_count=round(args.episode_seconds * args.fps),
                        fps=args.fps,
                    )
                except KeyboardInterrupt:
                    writer.discard_episode()
                    print("\nCurrent episode discarded.")
                    break
                decision = input("Save successful episode? [s]ave / [r]edo / [q]uit: ").strip().lower()
                if decision in {"s", "save", ""}:
                    writer.save_episode()
                    _append_episode_annotation(args.root, accepted, goal, plan)
                    accepted += 1
                else:
                    writer.discard_episode()
                    if decision in {"q", "quit"}:
                        break
            writer.finalize()
            finalized = True
    finally:
        if writer is not None and writer.dataset.episode_buffer["size"]:
            writer.discard_episode()
        if writer is not None and not finalized:
            writer.finalize()
        if preview is not None:
            preview.close()
        _close_devices(source, cameras)
    print(f"Saved {accepted}/{args.episodes} accepted episodes to {args.root}")
    return 0 if accepted == args.episodes else 3


def _parse_goals(value: str, episodes: int) -> list[str]:
    goals = [item.strip() for item in value.split(",") if item.strip()]
    unknown = [goal for goal in goals if goal not in {"left", "center", "right"}]
    if unknown:
        raise ValueError(f"unknown goal(s): {', '.join(unknown)}")
    if len(goals) != episodes:
        raise ValueError(f"goal sequence has {len(goals)} entries, expected {episodes}")
    return goals


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only Piper single-CAN demonstration recorder")
    subparsers = parser.add_subparsers(dest="command", required=True)

    probe = subparsers.add_parser("probe", help="check passive CAN streams and cameras")
    probe.add_argument("--can", default="can0")
    probe.add_argument("--duration", type=float, default=5.0)
    probe.add_argument("--external-camera", default=DEFAULT_EXTERNAL_CAMERA)
    probe.add_argument("--wrist-camera", default=DEFAULT_WRIST_CAMERA)
    probe.add_argument("--width", type=int, default=640)
    probe.add_argument("--height", type=int, default=480)
    probe.add_argument("--fps", type=int, default=10)
    probe.add_argument("--camera-fps", type=int, default=30)
    probe.add_argument("--preview", action="store_true")

    record = subparsers.add_parser("record", help="record accepted episodes into a LeRobot dataset")
    record.add_argument("--can", default="can0")
    record.add_argument("--root", type=Path, required=True)
    record.add_argument("--repo-id", required=True)
    record.add_argument("--episodes", type=int, default=10)
    record.add_argument(
        "--goal-sequence",
        default="left,center,right,left,center,right,left,center,right,center",
    )
    record.add_argument("--task", default="按示范搬运方块")
    record.add_argument("--layout-id", default="train-layout-01")
    record.add_argument("--episode-seconds", type=float, default=60.0)
    record.add_argument("--external-camera", default=DEFAULT_EXTERNAL_CAMERA)
    record.add_argument("--wrist-camera", default=DEFAULT_WRIST_CAMERA)
    record.add_argument("--width", type=int, default=640)
    record.add_argument("--height", type=int, default=480)
    record.add_argument("--fps", type=int, default=10)
    record.add_argument("--camera-fps", type=int, default=30)
    record.add_argument("--preview", action="store_true")
    record.add_argument("--dry-run", action="store_true")
    return parser


def _record_plan(args: argparse.Namespace) -> dict:
    return {
        "can": args.can,
        "root": str(args.root),
        "repo_id": args.repo_id,
        "episodes": args.episodes,
        "goal_sequence": _parse_goals(args.goal_sequence, args.episodes),
        "task": args.task,
        "layout_id": args.layout_id,
        "episode_seconds": args.episode_seconds,
        "fps": args.fps,
        "camera_fps": args.camera_fps,
        "image_size": [args.height, args.width],
        "external_camera": args.external_camera,
        "wrist_camera": args.wrist_camera,
        "preview": args.preview,
        "read_only_can": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "record":
        try:
            plan = _record_plan(args)
        except ValueError as error:
            parser.error(str(error))
        if args.dry_run:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        return _run_record(args, plan)
    return _run_probe(args)
