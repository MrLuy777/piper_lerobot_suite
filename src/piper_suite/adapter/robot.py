"""LeRobot Robot adapter for single-follower AgileX Piper control and observation."""

from __future__ import annotations

import concurrent.futures
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

import numpy as np
from lerobot.robots.config import RobotConfig
from lerobot.robots.robot import Robot

from piper_suite.config.machine import CameraConfig, MachineConfig
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.camera import (
    CameraFrame,
    OpenCVCamera,
    ThreadedCameraGrabber,
    check_camera_skew,
    warmup_cameras,
)
from piper_suite.hardware.can import PiperConnection, RawArmFrame
from piper_suite.hardware.safety import (
    DEFAULT_GRIPPER_STEP_M,
    GripperThrottle,
    adaptive_speed,
    clamp_limits,
    effective_joint_step,
    limit_step,
)
from piper_suite.specs import (
    ARM_DIM,
    ARM_NAMES,
    GRIPPER_INDEX,
    GRIPPER_LIMIT_M,
    NUM_JOINTS,
    mechanical_limits,
    raw_arm_to_si,
)


@dataclass
class SafetyConfig:
    """Runtime safety guard parameters enforced by ``PiperFollower``."""

    limits: list[tuple[float, float]] = field(default_factory=mechanical_limits)
    joint_step_rad: float = 0.08
    gripper_step_m: float = DEFAULT_GRIPPER_STEP_M
    state_timeout_s: float = 0.1
    camera_timeout_s: float = 0.5
    max_camera_skew_s: float = 0.08
    speed_mode: str = "auto"
    speed: int = 80
    speed_min: int = 3
    speed_gain: float = 1.0
    max_joint_spd: float = 3.0
    control_fps: float = 30.0
    gripper_effort: int = 1000
    gripper_deadband_m: float = 0.0005
    gripper_interval_s: float = 0.1
    gripper_throttle_step_m: float = GRIPPER_LIMIT_M
    disable_gripper: bool = False


@dataclass(kw_only=True)
class PiperFollowerConfig(RobotConfig):
    """LeRobot ``RobotConfig`` for the 7-DoF AgileX Piper follower arm."""

    can_interface: str = "can0"
    cameras: dict[str, CameraConfig] = field(
        default_factory=lambda: {
            "external": CameraConfig(path="/dev/video0", width=640, height=480, fps=30),
            "wrist": CameraConfig(path="/dev/video2", width=640, height=480, fps=30),
        }
    )
    execute: bool = True
    # Hardware-linked leader (single CAN): ``send_action`` becomes a no-op that never writes
    # to the bus. Used for teleoperated data collection; requires ``execute=False``.
    passive_follow: bool = False
    wait_fresh_timeout_s: float = 2.0
    min_arm_hz: float = 100.0
    safety: SafetyConfig = field(default_factory=SafetyConfig)

    @classmethod
    def from_machine_config(
        cls,
        machine: MachineConfig,
        *,
        execute: bool = True,
        safety: SafetyConfig | None = None,
        robot_id: str | None = "piper_follower",
    ) -> PiperFollowerConfig:
        return cls(
            id=robot_id,
            can_interface=machine.can_interface,
            cameras=dict(machine.cameras),
            execute=execute,
            safety=safety or SafetyConfig(),
        )


RobotConfig.register_subclass("piper_follower")(PiperFollowerConfig)


@dataclass(frozen=True)
class ObservationBundle:
    """Aligned robot observation plus hardware timing metadata for logging."""

    observation: dict[str, Any]
    state: np.ndarray
    arm_frame: RawArmFrame
    camera_frames: dict[str, CameraFrame]
    host_time_s: float
    state_age_s: float
    camera_age_s: float
    camera_skew_s: float


@dataclass(frozen=True)
class CommandStepResult:
    """Result of applying safety guards (and optionally sending CAN frames)."""

    command: list[float]
    limit_hits: int
    step_hits: int
    speed_pct: int | None
    gripper_sent: bool
    sent: bool


class PiperFollower(Robot):
    """LeRobot ``Robot`` implementation delegating to ``hardware/``."""

    config_class = PiperFollowerConfig
    name = "piper_follower"

    def __init__(
        self,
        config: PiperFollowerConfig,
        *,
        connection: PiperConnection | None = None,
        grabbers: Mapping[str, ThreadedCameraGrabber] | None = None,
        clock: Callable[[], float] = time.time,
        mono: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(config)
        self.config = config
        self._clock = clock
        self._mono = mono
        self._sleep = sleep
        self._connection = connection
        self._owns_connection = connection is None
        self._grabbers: dict[str, Any] = dict(grabbers) if grabbers is not None else {}
        self._owns_grabbers = grabbers is None
        self._connected = False
        self._last_command: list[float] | None = None
        self._last_state: list[float] | None = None
        # Optional per-observation hook (e.g. collection quality telemetry).
        self.telemetry_sink: Callable[[ObservationBundle], None] | None = None
        self._gripper_throttle = GripperThrottle(
            deadband_m=config.safety.gripper_deadband_m,
            min_interval_s=config.safety.gripper_interval_s,
            max_step_m=config.safety.gripper_throttle_step_m,
            disabled=config.safety.disable_gripper,
        )

    @cached_property
    def observation_features(self) -> dict[str, type | tuple[int, int, int]]:
        features: dict[str, type | tuple[int, int, int]] = {
            name: float for name in ARM_NAMES
        }
        for cam_name, cam_cfg in self.config.cameras.items():
            features[cam_name] = (cam_cfg.height, cam_cfg.width, 3)
        return features

    @cached_property
    def action_features(self) -> dict[str, type]:
        return {name: float for name in ARM_NAMES}

    @property
    def grabbers(self) -> dict[str, Any]:
        """Live camera grabbers (e.g. for a preview window)."""
        return self._grabbers

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def is_calibrated(self) -> bool:
        return True

    def calibrate(self) -> None:
        return None

    def configure(self) -> None:
        return None

    @property
    def last_command(self) -> list[float] | None:
        return list(self._last_command) if self._last_command is not None else None

    def connect(self, calibrate: bool = True) -> None:
        del calibrate
        if self._connected:
            return

        if self._connection is None:
            self._connection = PiperConnection(self.config.can_interface)
        self._connection.connect()

        try:
            if self._owns_grabbers and not self._grabbers:
                opened: dict[str, OpenCVCamera] = {}
                try:
                    for name, cam_cfg in self.config.cameras.items():
                        opened[name] = OpenCVCamera.from_config(cam_cfg)
                    # Flush cold-start/buffered frames so cameras start aligned.
                    with concurrent.futures.ThreadPoolExecutor(max_workers=max(len(opened), 1)) as pool:
                        warmup_cameras(opened, pool, rounds=2)
                    for name, cam in opened.items():
                        grabber = ThreadedCameraGrabber(name, cam, cam_cfg_fps(self.config.cameras[name]), mono=self._mono)
                        grabber.start()
                        self._grabbers[name] = grabber
                except Exception:
                    for grabber in self._grabbers.values():
                        grabber.close()
                    self._grabbers.clear()
                    for cam in opened.values():
                        cam.close()
                    raise
            else:
                for grabber in self._grabbers.values():
                    if hasattr(grabber, "start") and getattr(grabber, "_thread", None) is None:
                        grabber.start()

            frame = self._connection.wait_fresh(
                timeout_s=self.config.wait_fresh_timeout_s,
                max_age_s=self.config.safety.state_timeout_s,
                min_hz=self.config.min_arm_hz,
                clock=self._clock,
                mono=self._mono,
                sleep=self._sleep,
            )
            self._gripper_throttle.reset()

            if self.config.execute:
                baseline = self._connection.safe_enable(
                    speed=min(int(self.config.safety.speed), 20),
                    effort=int(self.config.safety.gripper_effort),
                    sleep=self._sleep,
                    mono=self._mono,
                )
                self._last_command = [float(x) for x in baseline]
                self._last_state = [float(x) for x in baseline]
            else:
                state = raw_arm_to_si(frame.state_joints, frame.state_gripper)
                self._last_command = [float(x) for x in state]
                self._last_state = [float(x) for x in state]

            self._connected = True
        except Exception:
            self.disconnect()
            raise

    def disconnect(self) -> None:
        errors: list[Exception] = []
        if self._connected and self.config.execute and self._connection is not None:
            try:
                self._connection.hold_current(speed=min(int(self.config.safety.speed), 20))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        if self._owns_grabbers:
            for grabber in self._grabbers.values():
                try:
                    grabber.close()
                    if hasattr(grabber, "camera") and grabber.camera is not None:
                        grabber.camera.close()
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)
            self._grabbers.clear()

        if self._owns_connection and self._connection is not None:
            try:
                self._connection.disconnect()
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        self._connected = False
        if errors:
            raise RuntimeFailure(f"断开 PiperFollower 时发生异常：{errors[0]}")

    def get_observation_bundle(self) -> ObservationBundle:
        """Read cameras first, then CAN state, then host timestamp (avoids false stale)."""
        if not self._connected or self._connection is None:
            raise RuntimeFailure("PiperFollower 尚未连接")

        camera_frames: dict[str, CameraFrame] = {}
        for name, grabber in self._grabbers.items():
            camera_frames[name] = grabber.latest(
                timeout_s=self.config.safety.camera_timeout_s,
                max_stale_s=self.config.safety.camera_timeout_s,
            )
        skew = check_camera_skew(camera_frames, max_skew_s=self.config.safety.max_camera_skew_s)

        arm_frame = self._connection.read_frame()
        now_unix = self._clock()

        state_age = max(
            now_unix - arm_frame.state_joint_timestamp,
            now_unix - arm_frame.state_gripper_timestamp,
        )
        if state_age > self.config.safety.state_timeout_s:
            raise RuntimeFailure(
                f"从臂状态过期：age={state_age:.3f} s > {self.config.safety.state_timeout_s:.3f} s"
            )
        camera_age = max(now_unix - frame.timestamp for frame in camera_frames.values())
        if camera_age > self.config.safety.camera_timeout_s:
            raise RuntimeFailure(
                f"相机帧过期：age={camera_age:.3f} s > {self.config.safety.camera_timeout_s:.3f} s"
            )

        state = raw_arm_to_si(arm_frame.state_joints, arm_frame.state_gripper)
        self._last_state = [float(x) for x in state]
        observation: dict[str, Any] = {
            name: float(state[idx]) for idx, name in enumerate(ARM_NAMES)
        }
        for name, frame in camera_frames.items():
            observation[name] = frame.image

        bundle = ObservationBundle(
            observation=observation,
            state=state,
            arm_frame=arm_frame,
            camera_frames=camera_frames,
            host_time_s=now_unix,
            state_age_s=float(state_age),
            camera_age_s=float(camera_age),
            camera_skew_s=skew,
        )
        if self.telemetry_sink is not None:
            self.telemetry_sink(bundle)
        return bundle

    def get_observation(self) -> dict[str, Any]:
        return self.get_observation_bundle().observation

    def filter_action(self, target: Sequence[float]) -> tuple[list[float], int, int]:
        """Apply envelope/mechanical clamp and single-step limit without emitting CAN."""
        if len(target) != ARM_DIM:
            raise ValidationError(f"动作维度必须为 {ARM_DIM}，收到 {len(target)}")
        safety = self.config.safety
        clamped, limit_hits = clamp_limits(target, safety.limits)
        if self._last_command is None:
            return clamped, limit_hits, 0
        limited, step_hits = limit_step(
            clamped,
            self._last_command,
            joint_step=safety.joint_step_rad,
            gripper_step=safety.gripper_step_m,
        )
        return limited, limit_hits, step_hits

    def send_vector_action(
        self,
        target: Sequence[float],
        *,
        now_s: float | None = None,
        current_state: Sequence[float] | None = None,
    ) -> CommandStepResult:
        """Apply safety filters and write CAN commands when ``execute=True``."""
        if not self._connected or self._connection is None:
            raise RuntimeFailure("PiperFollower 尚未连接")

        command, limit_hits, step_hits = self.filter_action(target)
        prev = self._last_command if self._last_command is not None else command
        state_ref = current_state if current_state is not None else self._last_state
        step_size = effective_joint_step(command, prev, state_ref, num_joints=NUM_JOINTS)
        self._last_command = list(command)

        if not self.config.execute:
            return CommandStepResult(
                command=command,
                limit_hits=limit_hits,
                step_hits=step_hits,
                speed_pct=None,
                gripper_sent=False,
                sent=False,
            )

        safety = self.config.safety
        if safety.speed_mode == "auto":
            period = 1.0 / max(safety.control_fps, 1.0)
            speed_pct = adaptive_speed(
                step_size,
                period,
                max_joint_spd=safety.max_joint_spd,
                gain=safety.speed_gain,
                low=safety.speed_min,
                high=safety.speed,
            )
        else:
            speed_pct = int(safety.speed)

        self._connection.send_joint_target(command[:NUM_JOINTS], speed=speed_pct)

        timestamp = self._clock() if now_s is None else float(now_s)
        gripper_cmd = self._gripper_throttle.next_command(command[GRIPPER_INDEX], timestamp)
        gripper_sent = gripper_cmd is not None
        if gripper_cmd is not None:
            self._connection.send_gripper_target(gripper_cmd, effort=safety.gripper_effort)

        return CommandStepResult(
            command=command,
            limit_hits=limit_hits,
            step_hits=step_hits,
            speed_pct=speed_pct,
            gripper_sent=gripper_sent,
            sent=True,
        )

    def send_action(self, action: Mapping[str, Any]) -> dict[str, Any]:
        """LeRobot ``Robot.send_action`` implementation."""
        if self.config.passive_follow:
            if self.config.execute:
                raise ValidationError("passive_follow 要求 execute=False，避免与主从硬件联动冲突")
            return {name: float(action[name]) for name in ARM_NAMES}
        if not self.config.execute:
            raise RuntimeFailure("PiperFollower 处于只读模式（execute=False），禁止调用 send_action")
        try:
            target = [float(action[name]) for name in ARM_NAMES]
        except KeyError as exc:
            raise ValidationError(f"action 缺少关节键：{exc}") from exc
        result = self.send_vector_action(target)
        return {name: result.command[idx] for idx, name in enumerate(ARM_NAMES)}


def cam_cfg_fps(cfg: CameraConfig) -> float:
    return float(cfg.fps)
