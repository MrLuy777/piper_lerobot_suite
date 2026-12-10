"""Core sampling primitives."""

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class RawArmFrame:
    state_joints: list[float]
    state_gripper: float
    action_joints: list[float]
    action_gripper: float
    state_joint_timestamp: float
    state_gripper_timestamp: float
    action_joint_timestamp: float
    action_gripper_timestamp: float
    state_joint_hz: float
    state_gripper_hz: float
    action_joint_hz: float
    action_gripper_hz: float


@dataclass(frozen=True)
class CameraFrame:
    image: np.ndarray
    timestamp: float


@dataclass(frozen=True)
class SynchronizedSample:
    state: np.ndarray
    action: np.ndarray
    state_raw: np.ndarray
    action_raw: np.ndarray
    images: dict[str, np.ndarray]
    stream_age_s: np.ndarray
    camera_age_s: np.ndarray
    stream_hz: np.ndarray
    host_timestamp: float


def raw_arm_to_si(joints_millidegrees: Sequence[float], gripper_micrometres: float) -> np.ndarray:
    """Convert six Piper joints and the gripper stroke to radians/metres."""
    if len(joints_millidegrees) != 6:
        raise ValueError(f"expected 6 joints, got {len(joints_millidegrees)}")
    joints_radians = np.deg2rad(np.asarray(joints_millidegrees, dtype=np.float64) / 1_000.0)
    return np.asarray([*joints_radians, gripper_micrometres / 1_000_000.0], dtype=np.float32)


class PiperReadOnlySource:
    """Receive Piper feedback/control frames without sending initialization commands."""

    def __init__(self, can_name: str, interface_factory=None):
        if interface_factory is None:
            from piper_sdk import C_PiperInterface_V3

            interface_factory = C_PiperInterface_V3
        self.interface = interface_factory(can_name=can_name)

    def connect(self) -> None:
        self.interface.ConnectPort(piper_init=False)

    def disconnect(self) -> None:
        self.interface.DisconnectPort()

    def read(self) -> RawArmFrame:
        state_joints_msg = self.interface.GetArmJointMsgs()
        action_joints_msg = self.interface.GetArmJointCtrl()
        if hasattr(self.interface, "GetArmGripperMsgs_V3"):
            state_gripper_msg = self.interface.GetArmGripperMsgs_V3()
            action_gripper_msg = self.interface.GetArmGripperCtrl_V3()
            if (int(state_gripper_msg.gripper_state.mode) != 0
                    or int(action_gripper_msg.gripper_ctrl.status_code) not in (0, 1, 2, 3)):
                raise RuntimeError("Piper collection requires gripper width mode for feedback and targets")
            state_gripper = state_gripper_msg.gripper_state.grippers_val
            action_gripper = action_gripper_msg.gripper_ctrl.grippers_val
        else:
            # Explicitly injected legacy/mock sources preserve their data contract.
            state_gripper_msg = self.interface.GetArmGripperMsgs()
            action_gripper_msg = self.interface.GetArmGripperCtrl()
            state_gripper = state_gripper_msg.gripper_state.grippers_angle
            action_gripper = action_gripper_msg.gripper_ctrl.grippers_angle

        def joints(message, field: str) -> list[float]:
            payload = getattr(message, field)
            return [float(getattr(payload, f"joint_{index}")) for index in range(1, 7)]

        return RawArmFrame(
            state_joints=joints(state_joints_msg, "joint_state"),
            state_gripper=float(state_gripper),
            action_joints=joints(action_joints_msg, "joint_ctrl"),
            action_gripper=float(action_gripper),
            state_joint_timestamp=float(state_joints_msg.time_stamp),
            state_gripper_timestamp=float(state_gripper_msg.time_stamp),
            action_joint_timestamp=float(action_joints_msg.time_stamp),
            action_gripper_timestamp=float(action_gripper_msg.time_stamp),
            state_joint_hz=float(state_joints_msg.Hz),
            state_gripper_hz=float(state_gripper_msg.Hz),
            action_joint_hz=float(action_joints_msg.Hz),
            action_gripper_hz=float(action_gripper_msg.Hz),
        )


class SampleSynchronizer:
    def __init__(self, max_stream_age_s: float = 0.2, max_camera_skew_s: float = 0.08):
        self.max_stream_age_s = max_stream_age_s
        self.max_camera_skew_s = max_camera_skew_s

    def build(
        self,
        arm: RawArmFrame,
        cameras: dict[str, CameraFrame],
        host_timestamp: float,
    ) -> SynchronizedSample:
        state_raw = np.asarray([*arm.state_joints, arm.state_gripper], dtype=np.float32)
        action_raw = np.asarray([*arm.action_joints, arm.action_gripper], dtype=np.float32)
        stream_timestamps = np.asarray(
            [
                arm.state_joint_timestamp,
                arm.state_gripper_timestamp,
                arm.action_joint_timestamp,
                arm.action_gripper_timestamp,
            ],
            dtype=np.float64,
        )
        stream_names = ("state_joints", "state_gripper", "action_joints", "action_gripper")
        stream_ages = host_timestamp - stream_timestamps
        for name, timestamp, age in zip(stream_names, stream_timestamps, stream_ages, strict=True):
            if timestamp <= 0:
                raise RuntimeError(f"missing stream: {name}")
            if name.startswith("state_") and age > self.max_stream_age_s:
                raise RuntimeError(f"stale stream: {name} (age={age:.3f}s)")
            if age < -0.05:
                raise RuntimeError(f"stream timestamp is in the future: {name} ({age:.3f}s)")
        if not cameras:
            raise RuntimeError("no camera frames")
        camera_timestamps = [frame.timestamp for frame in cameras.values()]
        camera_skew = max(camera_timestamps) - min(camera_timestamps)
        if camera_skew > self.max_camera_skew_s:
            raise RuntimeError(f"camera skew exceeds limit ({camera_skew:.3f}s)")
        return SynchronizedSample(
            state=raw_arm_to_si(arm.state_joints, arm.state_gripper),
            action=raw_arm_to_si(arm.action_joints, arm.action_gripper),
            state_raw=state_raw,
            action_raw=action_raw,
            images={name: frame.image for name, frame in cameras.items()},
            stream_age_s=np.asarray(stream_ages, dtype=np.float32),
            camera_age_s=np.asarray(
                [host_timestamp - frame.timestamp for frame in cameras.values()], dtype=np.float32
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
            host_timestamp=host_timestamp,
        )
