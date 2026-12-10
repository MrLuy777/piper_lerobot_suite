"""无硬件离线管线测试：用伪造的 RawArmFrame / CameraFrame 验证同步规则。

覆盖三条硬性约定：
- 正常输入产出 7 维样本与两路图像；
- ``action_*`` 可以很旧（leader 保持不动），只要时间戳 > 0 就通过；
- ``state_*`` 超过 200ms 报 ``stale stream``；时间戳为 0 报 ``missing stream``。

失败说明同步规则被放宽或收紧；逐条判定见 docs/01_数据采集/01_冒烟.md 的「验收」。
"""

import numpy as np
import pytest

from piper_collect.core import CameraFrame, RawArmFrame, SampleSynchronizer


def make_arm(host_timestamp: float, **overrides) -> RawArmFrame:
    """构造与 host_timestamp 同步的 RawArmFrame，可用 overrides 改单个时间戳。"""
    fields = {
        "state_joints": [0.0, 1_000.0, 2_000.0, 3_000.0, 4_000.0, 5_000.0],
        "state_gripper": 40_000.0,
        "action_joints": [10_000.0, 11_000.0, 12_000.0, 13_000.0, 14_000.0, 15_000.0],
        "action_gripper": 50_000.0,
        "state_joint_timestamp": host_timestamp,
        "state_gripper_timestamp": host_timestamp,
        "action_joint_timestamp": host_timestamp,
        "action_gripper_timestamp": host_timestamp,
        "state_joint_hz": 200.0,
        "state_gripper_hz": 200.0,
        "action_joint_hz": 200.0,
        "action_gripper_hz": 200.0,
    }
    fields.update(overrides)
    return RawArmFrame(**fields)


def make_cameras(host_timestamp: float, external_age: float = 0.0, wrist_age: float = 0.0):
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    return {
        "external": CameraFrame(image=image, timestamp=host_timestamp - external_age),
        "wrist": CameraFrame(image=image.copy(), timestamp=host_timestamp - wrist_age),
    }


def test_normal_input_produces_sample() -> None:
    """正常输入产出 7 维样本、mdeg→rad、gripper→0.04、两路图像；失败=基础换算或维度错。"""
    host = 100.0
    sample = SampleSynchronizer().build(make_arm(host), make_cameras(host), host_timestamp=host)

    assert sample.state.shape == (7,), f"state 应为 (7,)，实际 {sample.state.shape}"
    assert sample.action.shape == (7,), f"action 应为 (7,)，实际 {sample.action.shape}"
    assert sample.state_raw.shape == (7,)
    assert sample.action_raw.shape == (7,)
    assert sample.stream_age_s.shape == (4,), f"stream_age_s 应为 (4,)，实际 {sample.stream_age_s.shape}"
    assert sample.camera_age_s.shape == (2,), f"camera_age_s 应为 (2,)，实际 {sample.camera_age_s.shape}"
    assert sample.stream_hz.shape == (4,)
    assert sample.host_timestamp == host

    expected_state = np.deg2rad([0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    np.testing.assert_allclose(
        sample.state[:6], expected_state, atol=1e-6,
        err_msg="state 前 6 维没有把 mdeg 转成 rad",
    )
    assert sample.state[6] == pytest.approx(0.04), (
        f"gripper 40000μm 应转成 0.04m，实际 {sample.state[6]}"
    )
    assert set(sample.images) == {"external", "wrist"}, (
        f"图像路数不对：{sorted(sample.images)}"
    )
    assert sample.images["external"].shape == (48, 64, 3)


def test_old_action_timestamp_still_passes() -> None:
    """leader 保持不动时 action 帧可以很旧，只有 state 有 200ms 上限。

    失败=规则被误收紧成“action 也必须新鲜”，leader 静止时整段采集会丢帧。
    """
    host = 100.5
    arm = make_arm(
        host,
        action_joint_timestamp=host - 1.0,
        action_gripper_timestamp=host - 1.0,
    )

    sample = SampleSynchronizer().build(arm, make_cameras(host), host_timestamp=host)

    assert sample.stream_age_s[2] == pytest.approx(1.0, abs=1e-6), (
        f"action_joints 的 age 应为 1.0，实际 {sample.stream_age_s[2]}"
    )
    assert sample.stream_age_s[3] == pytest.approx(1.0, abs=1e-6)
    assert sample.action[6] == pytest.approx(0.05)


def test_stale_state_beyond_200ms_raises() -> None:
    """state 超过 200ms 必须拒绝；失败=阈值失效，过期反馈会被写进数据集。"""
    host = 100.3
    arm = make_arm(host, state_joint_timestamp=host - 0.21)

    with pytest.raises(RuntimeError, match="stale stream: state_joints"):
        SampleSynchronizer().build(arm, make_cameras(host), host_timestamp=host)


def test_zero_action_timestamp_raises_missing() -> None:
    """时间戳为 0 表示“没收到过”，必须报 missing；失败=会用不存在的流造样本。"""
    host = 100.0
    arm = make_arm(host, action_joint_timestamp=0.0)

    with pytest.raises(RuntimeError, match="missing stream: action_joints"):
        SampleSynchronizer().build(arm, make_cameras(host), host_timestamp=host)


def test_camera_skew_beyond_80ms_raises() -> None:
    """两路相机偏斜超过 80ms 必须拒绝；失败=腕部画面与状态不同步。"""
    host = 100.0
    cameras = make_cameras(host, external_age=0.1)

    with pytest.raises(RuntimeError, match="camera skew"):
        SampleSynchronizer().build(make_arm(host), cameras, host_timestamp=host)
