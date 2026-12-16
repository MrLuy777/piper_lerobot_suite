"""CAN bus connection wrapper for AgileX Piper via piper_sdk."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Self

import numpy as np

from piper_suite.errors import RuntimeFailure
from piper_suite.specs import (
    NUM_JOINTS,
    raw_arm_to_si,
    si_to_raw_gripper,
    si_to_raw_joints,
)

CTRL_MODE_CAN = 0x01
MOVE_MODE_JOINT = 0x01
GRIPPER_ENABLE_CLEAR_ERR = 0x03
GRIPPER_DEFAULT_EFFORT = 1000


@dataclass(frozen=True)
class RawArmFrame:
    """Raw feedback and control frames snapshot from a Piper CAN bus."""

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
class ArmStatusSnapshot:
    """Firmware status snapshot of the follower arm."""

    err_code: int
    ctrl_mode: int
    motion_status: int
    enabled_axes: tuple[bool, ...]
    gripper_mode: int

    @property
    def all_enabled(self) -> bool:
        return bool(self.enabled_axes) and all(self.enabled_axes)

    @property
    def any_enabled(self) -> bool:
        return any(self.enabled_axes)


def _extract_joints(message: object, field: str) -> list[float]:
    payload = getattr(message, field)
    return [float(getattr(payload, f"joint_{index}")) for index in range(1, NUM_JOINTS + 1)]


class PiperConnection:
    """Safe wrapper around ``C_PiperInterface_V3`` with explicit read-only connect.

    Connecting always uses ``ConnectPort(piper_init=False)`` so read-only tasks
    (check, collect, shadow) never emit enable, mode, or motion frames.
    """

    def __init__(
        self,
        can_interface: str = "can0",
        *,
        interface_factory: Callable | None = None,
    ) -> None:
        if interface_factory is None:
            from piper_sdk import C_PiperInterface_V3

            interface_factory = C_PiperInterface_V3
        self.can_interface = can_interface
        self.interface = interface_factory(can_name=can_interface)
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        """Open the bus once; repeated calls (shared by robot + teleoperator) are no-ops."""
        if self._connected:
            return
        self.interface.ConnectPort(piper_init=False)
        self._connected = True

    def disconnect(self) -> None:
        if self._connected:
            self.interface.DisconnectPort()
            self._connected = False

    def __enter__(self) -> Self:
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.disconnect()

    def read_frame(self) -> RawArmFrame:
        """Read current follower feedback and bus control frames without mutating arm state."""
        state_joints_msg = self.interface.GetArmJointMsgs()
        action_joints_msg = self.interface.GetArmJointCtrl()

        if hasattr(self.interface, "GetArmGripperMsgs_V3"):
            state_gripper_msg = self.interface.GetArmGripperMsgs_V3()
            action_gripper_msg = self.interface.GetArmGripperCtrl_V3()
            if (
                int(state_gripper_msg.gripper_state.mode) != 0
                or int(action_gripper_msg.gripper_ctrl.status_code) not in (0, 1, 2, 3)
            ):
                raise RuntimeFailure("夹爪处于非宽度模式（mode != 0）或状态码异常，SI 换算不成立")
            state_gripper = float(state_gripper_msg.gripper_state.grippers_val)
            action_gripper = float(action_gripper_msg.gripper_ctrl.grippers_val)
        else:
            state_gripper_msg = self.interface.GetArmGripperMsgs()
            action_gripper_msg = self.interface.GetArmGripperCtrl()
            state_gripper = float(state_gripper_msg.gripper_state.grippers_angle)
            action_gripper = float(action_gripper_msg.gripper_ctrl.grippers_angle)

        return RawArmFrame(
            state_joints=_extract_joints(state_joints_msg, "joint_state"),
            state_gripper=state_gripper,
            action_joints=_extract_joints(action_joints_msg, "joint_ctrl"),
            action_gripper=action_gripper,
            state_joint_timestamp=float(state_joints_msg.time_stamp),
            state_gripper_timestamp=float(state_gripper_msg.time_stamp),
            action_joint_timestamp=float(action_joints_msg.time_stamp),
            action_gripper_timestamp=float(action_gripper_msg.time_stamp),
            state_joint_hz=float(state_joints_msg.Hz),
            state_gripper_hz=float(state_gripper_msg.Hz),
            action_joint_hz=float(action_joints_msg.Hz),
            action_gripper_hz=float(action_gripper_msg.Hz),
        )

    def read_si_state(self) -> np.ndarray:
        """Read current 7-DoF follower feedback in SI units (rad, m)."""
        frame = self.read_frame()
        return raw_arm_to_si(frame.state_joints, frame.state_gripper)

    def read_status(self) -> ArmStatusSnapshot:
        """Read firmware error code, control mode, motor enable bits, and gripper mode."""
        arm_status = self.interface.GetArmStatus().arm_status
        enabled = tuple(bool(item) for item in self.interface.GetArmEnableStatus())
        if hasattr(self.interface, "GetArmGripperMsgs_V3"):
            gripper_mode = int(self.interface.GetArmGripperMsgs_V3().gripper_state.mode)
        else:
            gripper_mode = 0
        return ArmStatusSnapshot(
            err_code=int(arm_status.err_code),
            ctrl_mode=int(arm_status.ctrl_mode),
            motion_status=int(arm_status.motion_status),
            enabled_axes=enabled,
            gripper_mode=gripper_mode,
        )

    def wait_fresh(
        self,
        *,
        timeout_s: float = 2.0,
        max_age_s: float = 0.2,
        min_hz: float = 100.0,
        clock: Callable[[], float] = time.time,
        mono: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> RawArmFrame:
        """Wait until follower state timestamps are fresh and SDK Hz estimates stabilize."""
        deadline = mono() + max(timeout_s, 0.0)
        last: RawArmFrame | None = None
        while mono() <= deadline:
            frame = self.read_frame()
            last = frame
            now = clock()
            age = max(
                now - frame.state_joint_timestamp,
                now - frame.state_gripper_timestamp,
            )
            if (
                frame.state_joint_timestamp > 0
                and frame.state_gripper_timestamp > 0
                and 0.0 <= age <= max_age_s
                and frame.state_joint_hz >= min_hz
                and frame.state_gripper_hz >= min_hz
            ):
                return frame
            sleep(0.05)

        if last is None:
            raise RuntimeFailure(f"CAN ({self.can_interface}) 未收到任何状态帧")
        now = clock()
        age = max(now - last.state_joint_timestamp, now - last.state_gripper_timestamp)
        raise RuntimeFailure(
            f"等待新鲜状态帧超时（{self.can_interface}）：age={age:.3f} s，"
            f"Hz={last.state_joint_hz:.0f}/{last.state_gripper_hz:.0f}"
        )

    def send_joint_target(self, joints_rad: Sequence[float], speed: int) -> None:
        """Send 6-DoF joint target (rad) with firmware speed percentage."""
        self.interface.ModeCtrl(CTRL_MODE_CAN, MOVE_MODE_JOINT, int(speed), 0x00)
        self.interface.JointCtrl(*si_to_raw_joints(joints_rad))

    def send_gripper_target(
        self,
        gripper_m: float,
        effort: int = GRIPPER_DEFAULT_EFFORT,
    ) -> None:
        """Send gripper opening target (m)."""
        raw = max(si_to_raw_gripper(gripper_m), 0)
        self.interface.GripperCtrl(raw, int(effort), GRIPPER_ENABLE_CLEAR_ERR, 0)

    def safe_enable(
        self,
        *,
        speed: int = 10,
        effort: int = 1000,
        wait_timeout_s: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
        mono: Callable[[], float] = time.monotonic,
    ) -> np.ndarray:
        """Align target to current feedback before enabling motors (prevents jump)."""
        current = self.read_si_state()
        self.send_joint_target(current[:NUM_JOINTS], speed=speed)
        self.send_gripper_target(float(current[NUM_JOINTS]), effort=effort)
        sleep(0.2)
        if not all(self.interface.GetArmEnableStatus()):
            self.interface.EnablePiper()
            deadline = mono() + wait_timeout_s
            while mono() < deadline and not all(self.interface.GetArmEnableStatus()):
                sleep(0.1)
            if not all(self.interface.GetArmEnableStatus()):
                raise RuntimeFailure("使能未全部成功")
        return current

    def hold_current(self, *, speed: int = 10) -> np.ndarray:
        """Re-send current joint positions so firmware holds position."""
        current = self.read_si_state()
        self.send_joint_target(current[:NUM_JOINTS], speed=min(int(speed), 20))
        return current

    def disable(self, *, wait_s: float = 0.5, sleep: Callable[[float], None] = time.sleep) -> tuple[bool, ...]:
        """Disable all motors and return resulting enable status."""
        self.interface.DisablePiper()
        if wait_s > 0:
            sleep(wait_s)
        return tuple(bool(item) for item in self.interface.GetArmEnableStatus())
