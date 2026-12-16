"""LeRobot ``Teleoperator`` for the Piper leader arm sharing the follower's CAN bus.

On the Piper master/slave setup the leader's control frames are visible on the same CAN
bus as the follower's feedback. The follower is driven by the hardware link, so this
teleoperator only *reads* the leader command frames; it never writes to the bus.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lerobot.teleoperators.config import TeleoperatorConfig
from lerobot.teleoperators.teleoperator import Teleoperator

from piper_suite.errors import RuntimeFailure
from piper_suite.hardware.can import PiperConnection, RawArmFrame
from piper_suite.specs import ARM_NAMES, raw_arm_to_si


@dataclass
class ResolvedAction:
    """Leader command in SI units plus the stream timestamps it was resolved from."""

    action: list[float]
    joint_timestamp: float
    gripper_timestamp: float
    joint_hz: float
    gripper_hz: float


def resolve_action(arm: RawArmFrame, *, require_action_streams: bool = False) -> ResolvedAction:
    """Pick the leader command from ``arm``.

    Before the leader moves, piper_sdk holds zeros for the control frames. Unless
    ``require_action_streams`` is set, mirror the follower pose in that case.
    """
    joints, joint_ts, joint_hz = arm.action_joints, arm.action_joint_timestamp, arm.action_joint_hz
    if joint_ts <= 0 and not require_action_streams:
        joints, joint_ts, joint_hz = arm.state_joints, arm.state_joint_timestamp, arm.state_joint_hz

    gripper, gripper_ts, gripper_hz = (
        arm.action_gripper,
        arm.action_gripper_timestamp,
        arm.action_gripper_hz,
    )
    if gripper_ts <= 0 and not require_action_streams:
        gripper, gripper_ts, gripper_hz = (
            arm.state_gripper,
            arm.state_gripper_timestamp,
            arm.state_gripper_hz,
        )

    if joint_ts <= 0:
        raise RuntimeFailure("missing stream: action_joints")
    if gripper_ts <= 0:
        raise RuntimeFailure("missing stream: action_gripper")
    values = raw_arm_to_si(joints, gripper)
    return ResolvedAction([float(v) for v in values], joint_ts, gripper_ts, joint_hz, gripper_hz)


@TeleoperatorConfig.register_subclass("piper_leader")
@dataclass(kw_only=True)
class PiperLeaderConfig(TeleoperatorConfig):
    """Config for the read-only Piper leader teleoperator."""

    can_interface: str = "can0"
    # Mirror the follower pose until the leader publishes its first command frame.
    require_action_streams: bool = False


class PiperLeader(Teleoperator):
    """Reads leader arm command frames from a (shared) ``PiperConnection``."""

    config_class = PiperLeaderConfig
    name = "piper_leader"

    def __init__(
        self,
        config: PiperLeaderConfig,
        *,
        connection: PiperConnection | None = None,
    ) -> None:
        super().__init__(config)
        self.config = config
        self._connection = connection
        self._owns_connection = connection is None
        self._connected = False

    @property
    def action_features(self) -> dict[str, type]:
        return {name: float for name in ARM_NAMES}

    @property
    def feedback_features(self) -> dict:
        return {}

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

    def connect(self, calibrate: bool = True) -> None:
        del calibrate
        if self._connected:
            return
        if self._connection is None:
            self._connection = PiperConnection(self.config.can_interface)
        # Idempotent: the follower may already have opened the shared bus.
        self._connection.connect()
        self._connected = True

    def get_action(self) -> dict[str, Any]:
        if not self._connected or self._connection is None:
            raise RuntimeFailure("PiperLeader 尚未连接")
        resolved = resolve_action(
            self._connection.read_frame(),
            require_action_streams=self.config.require_action_streams,
        )
        return {name: resolved.action[idx] for idx, name in enumerate(ARM_NAMES)}

    def send_feedback(self, feedback: dict[str, Any]) -> None:
        del feedback  # the leader has no feedback channel

    def disconnect(self) -> None:
        if self._owns_connection and self._connection is not None and self._connected:
            self._connection.disconnect()
        self._connected = False
