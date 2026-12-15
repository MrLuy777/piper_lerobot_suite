"""Runtime diagnostic checks (pure runtime, decoupled from pytest)."""

from __future__ import annotations

import concurrent.futures
import math
import shutil
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from piper_suite.config.machine import CameraConfig, MachineConfig, load_machine_config
from piper_suite.errors import RuntimeFailure
from piper_suite.specs import JOINT_LIMITS_DEG

REQUIRED_SYSTEM_TOOLS: tuple[str, ...] = ("ip", "candump", "v4l2-ctl", "ffmpeg")
DEFAULT_MIN_ARM_HZ = 150.0
DEFAULT_MAX_ARM_AGE_S = 0.2
DEFAULT_LIMIT_TOLERANCE_DEG = 1.0


@dataclass(frozen=True)
class CheckItem:
    """Single pass/fail diagnostic item."""

    name: str
    ok: bool
    detail: str = ""


@dataclass
class CheckReport:
    """Structured diagnostic result."""

    items: list[CheckItem] = field(default_factory=list)
    info: list[str] = field(default_factory=list)
    metrics: dict[str, object] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return all(item.ok for item in self.items)

    @property
    def failures(self) -> int:
        return sum(1 for item in self.items if not item.ok)


def check_system_tools(
    tools: Sequence[str] = REQUIRED_SYSTEM_TOOLS,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> CheckReport:
    """Verify host CLI tools needed for CAN, V4L2 camera, and video encoding."""
    report = CheckReport()
    for tool in tools:
        located = which_fn(tool)
        if located:
            report.items.append(CheckItem(name=f"tool:{tool}", ok=True, detail=located))
        else:
            report.items.append(CheckItem(name=f"tool:{tool}", ok=False, detail=f"未找到 {tool}"))
    return report


def check_machine_config(path: Path | str, *, check_devices: bool = True) -> MachineConfig:
    """Validate ``machine.toml`` and optionally verify camera device paths exist."""
    return load_machine_config(path, check_devices=check_devices)


def check_can_link(
    can_interface: str = "can0",
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    run_fn=subprocess.run,
) -> CheckReport:
    """Read-only check of SocketCAN link state, 1 Mbps bitrate, and ERROR-ACTIVE."""
    report = CheckReport()
    if not which_fn("ip"):
        report.items.append(CheckItem(name="ip", ok=False, detail="缺少 ip 命令（iproute2）"))
        return report

    proc = run_fn(
        ["ip", "-details", "link", "show", can_interface],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()[0:1]
        report.items.append(
            CheckItem(
                name=f"can:{can_interface}",
                ok=False,
                detail=f"接口 {can_interface} 不可查询：{''.join(err)}",
            )
        )
        return report

    details = proc.stdout
    checks = (
        ("state UP", "state UP"),
        ("bitrate 1000000", "bitrate 1000000"),
        ("ERROR-ACTIVE", "can state ERROR-ACTIVE"),
    )
    for label, pattern in checks:
        ok = pattern in details
        report.items.append(CheckItem(name=label, ok=ok, detail="" if ok else f"未检测到 {pattern}"))
    return report


def check_arm_state(
    conn: object,
    *,
    wait_s: float = 2.0,
    min_hz: float = DEFAULT_MIN_ARM_HZ,
    max_age_s: float = DEFAULT_MAX_ARM_AGE_S,
    tol_deg: float = DEFAULT_LIMIT_TOLERANCE_DEG,
    clock: Callable[[], float] = time.time,
) -> CheckReport:
    """Read-only check of single-follower CAN stream health, gripper mode, and limits."""
    frame = conn.wait_fresh(timeout_s=wait_s, max_age_s=max_age_s, min_hz=1.0, clock=clock)
    status = conn.read_status()
    now = clock()
    age = max(now - frame.state_joint_timestamp, now - frame.state_gripper_timestamp)
    degrees = [val / 1000.0 for val in frame.state_joints]
    gripper_mm = frame.state_gripper / 1000.0

    outside = [
        f"j{idx + 1}={deg:.1f}°"
        for idx, deg in enumerate(degrees)
        if not (JOINT_LIMITS_DEG[idx][0] - tol_deg <= deg <= JOINT_LIMITS_DEG[idx][1] + tol_deg)
    ]

    report = CheckReport(
        items=[
            CheckItem(
                name="joint_hz",
                ok=frame.state_joint_hz >= min_hz,
                detail=f"{frame.state_joint_hz:.0f} Hz (要求 ≥{min_hz:.0f})",
            ),
            CheckItem(
                name="gripper_hz",
                ok=frame.state_gripper_hz >= min_hz,
                detail=f"{frame.state_gripper_hz:.0f} Hz (要求 ≥{min_hz:.0f})",
            ),
            CheckItem(
                name="timestamp_age",
                ok=0.0 <= age <= max_age_s,
                detail=f"{age:.3f} s (上限 {max_age_s:.3f} s)",
            ),
            CheckItem(
                name="gripper_mode",
                ok=status.gripper_mode == 0,
                detail="宽度模式 (0)" if status.gripper_mode == 0 else f"模式={status.gripper_mode}（非宽度）",
            ),
            CheckItem(
                name="joint_limits",
                ok=not outside,
                detail="均在机械限位内" if not outside else "，".join(outside),
            ),
            CheckItem(
                name="err_code",
                ok=status.err_code == 0,
                detail=f"err_code={status.err_code}",
            ),
        ],
        info=[
            f"关节 {', '.join(f'{deg:.1f}' for deg in degrees)} °；夹爪 {gripper_mm:.2f} mm",
            (
                f"使能 {sum(status.enabled_axes)}/{len(status.enabled_axes)}；"
                f"ctrl_mode {status.ctrl_mode}；motion_status {status.motion_status}"
            ),
        ],
        metrics={
            "degrees": [round(deg, 3) for deg in degrees],
            "gripper_mm": round(gripper_mm, 3),
            "joint_hz": frame.state_joint_hz,
            "gripper_hz": frame.state_gripper_hz,
            "age_s": round(age, 4),
            "err_code": status.err_code,
        },
    )
    return report


def check_cameras_only(
    external_cfg: CameraConfig,
    wrist_cfg: CameraConfig,
    *,
    samples: int = 5,
    max_skew_s: float = 0.08,
    camera_factory: Callable[[CameraConfig], object] | None = None,
) -> CheckReport:
    """Verify dual cameras independently without CAN/leader streams (single-arm friendly)."""
    from piper_suite.hardware.camera import (
        OpenCVCamera,
        check_camera_skew,
        read_cameras_parallel,
        warmup_cameras,
    )

    if samples < 2:
        raise ValueError("samples 必须 >= 2 以计算实际帧率")

    factory = camera_factory or OpenCVCamera.from_config
    report = CheckReport()
    cameras: dict[str, object] = {}
    try:
        for name, cfg in (("external", external_cfg), ("wrist", wrist_cfg)):
            try:
                cameras[name] = factory(cfg)
                report.items.append(
                    CheckItem(
                        name=f"open:{name}",
                        ok=True,
                        detail=f"{cfg.path} ({cfg.width}x{cfg.height}@{cfg.fps} fourcc={cfg.fourcc or 'default'})",
                    )
                )
            except Exception as exc:  # noqa: BLE001
                report.items.append(CheckItem(name=f"open:{name}", ok=False, detail=str(exc)))
                return report

        skews: list[float] = []
        timestamps: dict[str, list[float]] = {"external": [], "wrist": []}
        shapes: dict[str, tuple[int, ...]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(len(cameras), 1)) as pool:
            # Drain cold-start frames concurrently so startup exposure lag does not skew sample 0.
            warmup_cameras(cameras, pool, rounds=2)
            for _ in range(samples):
                pair = read_cameras_parallel(cameras, pool)
                for name, frame in pair.items():
                    timestamps[name].append(frame.timestamp)
                    shapes[name] = frame.image.shape
                try:
                    skew = check_camera_skew(pair, max_skew_s=max_skew_s)
                    skews.append(skew)
                except RuntimeFailure as exc:
                    report.items.append(CheckItem(name="camera_skew", ok=False, detail=str(exc)))
                    return report

        for name, cfg in (("external", external_cfg), ("wrist", wrist_cfg)):
            dt = timestamps[name][-1] - timestamps[name][0]
            measured_fps = (samples - 1) / dt if dt > 0 else math.inf
            expected_shape = (cfg.height, cfg.width, 3)
            report.items.append(
                CheckItem(
                    name=f"shape:{name}",
                    ok=shapes[name] == expected_shape,
                    detail=f"{shapes[name]} (预期 {expected_shape})",
                )
            )
            report.metrics[f"{name}_measured_fps"] = round(measured_fps, 2)

        max_measured_skew = max(skews)
        report.items.append(
            CheckItem(
                name="camera_skew",
                ok=max_measured_skew <= max_skew_s,
                detail=f"max skew={max_measured_skew:.4f} s (上限 {max_skew_s:.3f} s)",
            )
        )
        report.metrics["max_skew_s"] = round(max_measured_skew, 4)
        return report
    finally:
        for cam in cameras.values():
            cam.close()
