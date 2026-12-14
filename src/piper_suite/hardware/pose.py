"""Safe arm pose inspection, dataset start-pose computation, goto, release, and hold."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.can import PiperConnection
from piper_suite.specs import (
    GRIPPER_INDEX,
    GRIPPER_LIMIT_MM,
    JOINT_LIMITS_DEG,
    NUM_JOINTS,
    STATE_KEY,
)


@dataclass(frozen=True)
class PoseShowResult:
    """Result of inspecting current pose against an optional target."""

    current_deg: list[float]
    current_grip_mm: float
    target_deg: list[float] | None = None
    target_grip_mm: float | None = None
    max_delta_deg: float | None = None
    within_tol: bool | None = None


def parse_target_text(text: str) -> tuple[list[float], float]:
    """Parse ``j1,j2,j3,j4,j5,j6,gripper_mm`` string into degrees and mm."""
    parts = [item.strip() for item in text.split(",") if item.strip()]
    if len(parts) != 7:
        raise ValidationError(f"--target 需要 7 个数（6 关节度 + 夹爪 mm），收到 {len(parts)} 个")
    try:
        values = [float(item) for item in parts]
    except ValueError as exc:
        raise ValidationError(f"--target 含非数字项：{text}") from exc
    return values[:NUM_JOINTS], values[GRIPPER_INDEX]


def target_from_dataset(root: Path | str, episodes: Sequence[int] | None = None) -> tuple[list[float], float]:
    """Compute mean frame-0 pose across selected episodes (returns degrees and mm)."""
    root_path = Path(root)
    paths = sorted((root_path / "data").glob("chunk-*/*.parquet"))
    if not paths:
        raise ValidationError(f"不是 LeRobot 数据集（没有 data/chunk-*/*.parquet）：{root_path}")

    wanted = set(episodes) if episodes is not None else None
    rows = []
    for path in paths:
        table = pq.read_table(path, columns=[STATE_KEY, "episode_index", "frame_index"])
        for state, episode, frame in zip(
            table.column(STATE_KEY).to_pylist(),
            table.column("episode_index").to_pylist(),
            table.column("frame_index").to_pylist(),
            strict=True,
        ):
            if int(frame) != 0:
                continue
            if wanted is not None and int(episode) not in wanted:
                continue
            rows.append(state)
    if not rows:
        raise ValidationError(f"数据集中没有匹配的 episode 首帧（episodes={episodes}）：{root_path}")

    mean = np.asarray(rows, dtype=np.float64).mean(axis=0)
    degrees = [math.degrees(float(value)) for value in mean[:NUM_JOINTS]]
    return degrees, float(mean[GRIPPER_INDEX]) * 1000.0


def check_pose_limits(degrees: Sequence[float], gripper_mm: float) -> list[str]:
    """Return human-readable violations against mechanical joint and gripper limits."""
    problems: list[str] = []
    for index, value in enumerate(degrees):
        low, high = JOINT_LIMITS_DEG[index]
        if not low <= float(value) <= high:
            problems.append(f"j{index + 1}={value:.1f}° 超出 [{low}, {high}]")
    if not 0.0 <= float(gripper_mm) <= GRIPPER_LIMIT_MM:
        problems.append(f"夹爪 {gripper_mm:.1f} mm 超出 [0, {GRIPPER_LIMIT_MM}]")
    return problems


def format_pose(degrees: Sequence[float], gripper_mm: float) -> str:
    joints = "  ".join(f"j{index + 1} {value:6.1f}" for index, value in enumerate(degrees))
    return f"{joints}  夹爪 {gripper_mm:5.1f} mm"


def _read_pose_deg_mm(conn: PiperConnection) -> tuple[list[float], float]:
    frame = conn.read_frame()
    degrees = [val / 1000.0 for val in frame.state_joints]
    gripper_mm = frame.state_gripper / 1000.0
    return degrees, gripper_mm


def _send_pose_deg_mm(
    conn: PiperConnection,
    degrees: Sequence[float],
    gripper_mm: float | None,
    *,
    speed: int,
) -> None:
    joints_rad = [math.radians(float(deg)) for deg in degrees]
    conn.send_joint_target(joints_rad, speed=speed)
    if gripper_mm is not None:
        conn.send_gripper_target(float(gripper_mm) / 1000.0, effort=1000)


def show_pose(
    conn: PiperConnection,
    *,
    target: tuple[Sequence[float], float] | None = None,
    tol_deg: float = 15.0,
) -> PoseShowResult:
    """Read current pose and optionally evaluate deviation against ``target``."""
    conn.wait_fresh(min_hz=1.0)
    current_deg, current_grip = _read_pose_deg_mm(conn)
    if target is None:
        return PoseShowResult(current_deg=current_deg, current_grip_mm=current_grip)

    target_deg = [float(val) for val in target[0]]
    target_grip = float(target[1])
    deltas = [t - c for t, c in zip(target_deg, current_deg, strict=True)]
    worst = max(abs(d) for d in deltas)
    return PoseShowResult(
        current_deg=current_deg,
        current_grip_mm=current_grip,
        target_deg=target_deg,
        target_grip_mm=target_grip,
        max_delta_deg=worst,
        within_tol=worst <= tol_deg,
    )


def goto_pose(
    conn: PiperConnection,
    target_deg: Sequence[float],
    target_grip_mm: float,
    *,
    speed: int = 10,
    dry_run: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    mono: Callable[[], float] = time.monotonic,
) -> PoseShowResult:
    """Move follower arm smoothly to target using single-shot firmware interpolation."""
    problems = check_pose_limits(target_deg, target_grip_mm)
    if problems:
        raise ValidationError("目标超出机械限位：" + "；".join(problems))

    conn.wait_fresh(min_hz=1.0)
    start_deg, start_grip = _read_pose_deg_mm(conn)
    distance = max(abs(float(t) - s) for t, s in zip(target_deg, start_deg, strict=True))

    if dry_run:
        return PoseShowResult(
            current_deg=start_deg,
            current_grip_mm=start_grip,
            target_deg=list(target_deg),
            target_grip_mm=float(target_grip_mm),
            max_delta_deg=distance,
            within_tol=True,
        )

    conn.safe_enable(speed=min(int(speed), 10), sleep=sleep, mono=mono)

    # Set gripper once before joint interpolation so 0x159 does not twitch during motion.
    if abs(float(target_grip_mm) - start_grip) > 0.5:
        _send_pose_deg_mm(conn, start_deg, target_grip_mm, speed=min(int(speed), 10))
        sleep(0.5)

    _send_pose_deg_mm(conn, target_deg, None, speed=int(speed))

    timeout = mono() + max(20.0, distance * 0.5) + 10.0
    last = start_deg
    last_move_t = mono()
    try:
        while True:
            sleep(0.1)
            actual_deg, _ = _read_pose_deg_mm(conn)
            if max(abs(a - float(t)) for a, t in zip(actual_deg, target_deg, strict=True)) <= 0.5:
                break
            if max(abs(a - b) for a, b in zip(actual_deg, last, strict=True)) > 0.15:
                last, last_move_t = actual_deg, mono()
            elif mono() - last_move_t > 2.0:
                _send_pose_deg_mm(conn, actual_deg, None, speed=int(speed))
                raise RuntimeFailure("2 s 没有位移，可能卡住或目标不可达，已停发")
            if mono() > timeout:
                _send_pose_deg_mm(conn, actual_deg, None, speed=int(speed))
                raise RuntimeFailure("超时仍未到位，已停发")
    except KeyboardInterrupt:
        actual_deg, _ = _read_pose_deg_mm(conn)
        _send_pose_deg_mm(conn, actual_deg, None, speed=int(speed))
        raise

    actual_deg, actual_grip = _read_pose_deg_mm(conn)
    worst = max(abs(a - float(t)) for a, t in zip(actual_deg, target_deg, strict=True))
    return PoseShowResult(
        current_deg=actual_deg,
        current_grip_mm=actual_grip,
        target_deg=list(target_deg),
        target_grip_mm=float(target_grip_mm),
        max_delta_deg=worst,
        within_tol=worst <= 1.0,
    )


def release_pose(conn: PiperConnection, *, sleep: Callable[[float], None] = time.sleep) -> None:
    """Disable follower motors and verify none remain enabled."""
    conn.wait_fresh(min_hz=1.0)
    enabled = conn.disable(wait_s=0.5, sleep=sleep)
    if any(enabled):
        raise RuntimeFailure(f"仍有电机使能：{enabled}")


def hold_pose(
    conn: PiperConnection,
    *,
    speed: int = 10,
    sleep: Callable[[float], None] = time.sleep,
    mono: Callable[[], float] = time.monotonic,
) -> tuple[list[float], float]:
    """Re-enable motors while aligning target to current measured pose."""
    conn.wait_fresh(min_hz=1.0)
    conn.safe_enable(speed=min(int(speed), 10), sleep=sleep, mono=mono)
    return _read_pose_deg_mm(conn)
