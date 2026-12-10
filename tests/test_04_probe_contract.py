"""probe 报告契约：`probe_snapshot` 的字段与 valid 判定。

对应 01_数据采集/01 冒烟：probe 的 JSON 是这一步的验收判据，字段契约不能漂。
判定细节见 docs/01_数据采集/01_冒烟.md 的「验收」。
"""

import numpy as np
import pytest

from piper_collect.cli import probe_snapshot
from piper_collect.core import CameraFrame, RawArmFrame


def make_arm(host: float, **overrides) -> RawArmFrame:
    fields = {
        "state_joints": [0.0] * 6,
        "state_gripper": 0.0,
        "action_joints": [1.0] * 6,
        "action_gripper": 1.0,
        "state_joint_timestamp": host,
        "state_gripper_timestamp": host,
        "action_joint_timestamp": host,
        "action_gripper_timestamp": host,
        "state_joint_hz": 200.0,
        "state_gripper_hz": 200.0,
        "action_joint_hz": 30.0,
        "action_gripper_hz": 30.0,
    }
    fields.update(overrides)
    return RawArmFrame(**fields)


def make_cameras(host: float, age: float = 0.0) -> dict:
    image = np.zeros((480, 640, 3), dtype=np.uint8)
    return {
        "external": CameraFrame(image=image, timestamp=host - age),
        "wrist": CameraFrame(image=image.copy(), timestamp=host - age),
    }


def test_report_exposes_fields_needed_by_acceptance() -> None:
    """报告必须含 valid/error/stream_hz/stream_age_s/camera_shapes；失败=probe 输出契约变了。"""
    host = 100.0
    report = probe_snapshot(make_arm(host), make_cameras(host), host_timestamp=host)

    assert set(report) == {
        "valid",
        "error",
        "stream_hz",
        "stream_age_s",
        "camera_shapes",
        "camera_timestamps",
    }, f"probe 报告字段变了：{sorted(report)}"
    assert report["valid"] is True
    assert report["error"] is None
    assert set(report["stream_hz"]) == {
        "follower_joints",
        "follower_gripper",
        "leader_joints",
        "leader_gripper",
    }, "四路流名必须是 follower_joints/follower_gripper/leader_joints/leader_gripper"
    assert report["camera_shapes"] == {
        "external": [480, 640, 3],
        "wrist": [480, 640, 3],
    }


def test_zero_hz_stream_is_invalid() -> None:
    """任一路 0 Hz → valid=false 且 error 指向 0 Hz；失败=probe 会把坏链路报成成功。"""
    host = 100.0
    arm = make_arm(host, action_joint_hz=0.0, action_gripper_hz=0.0)
    report = probe_snapshot(arm, make_cameras(host), host_timestamp=host)

    assert report["valid"] is False
    assert "0 Hz" in (report["error"] or ""), f"error 未指出 0 Hz：{report['error']!r}"
    assert report["stream_hz"]["leader_joints"] == 0.0


def test_stale_feedback_is_reported_as_error() -> None:
    """state 过期时 valid=false、error 带 stale、age 为空；失败=过期快照会被当成有效。"""
    host = 100.5
    arm = make_arm(host, state_joint_timestamp=host - 0.5)
    report = probe_snapshot(arm, make_cameras(host), host_timestamp=host)

    assert report["valid"] is False
    assert "stale stream" in (report["error"] or ""), f"error 未指出 stale：{report['error']!r}"
    assert report["stream_age_s"] == {}, "无效快照不应给出 stream_age_s"


if __name__ == "__main__":
    pytest.main([__file__])
