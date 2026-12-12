"""infer.py 的纯逻辑契约：包络交集、单步限幅、动作流填充、8 路观测构造。

失败=包络余量、限幅顺序（先包络后单步）、动作流填法或观测 key 被改坏。
"""

import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "lib"))

import infer

from piper_collect.core import CameraFrame, RawArmFrame


# 数据集 action 的 min/max 口径（2026-12-11 那批 16 集）
def make_stats():
    return {
        "action": {
            "min": [0.688, 0.34, -1.721, -0.595, 0.557, -0.581, 0.013],
            "max": [1.935, 2.147, -0.542, 0.595, 1.222, 0.895, 0.073],
        }
    }


def make_arm(**overrides):
    values = {
        "state_joints": [82600.0, 89500.0, -67500.0, 4900.0, 63500.0, 14800.0],
        "state_gripper": 61300.0,
        "action_joints": [0.0] * 6,
        "action_gripper": 0.0,
        "state_joint_timestamp": 1000.0,
        "state_gripper_timestamp": 1000.0,
        "action_joint_timestamp": 0.0,
        "action_gripper_timestamp": 0.0,
        "state_joint_hz": 200.0,
        "state_gripper_hz": 200.0,
        "action_joint_hz": 0.0,
        "action_gripper_hz": 0.0,
    }
    values.update(overrides)
    return RawArmFrame(**values)


def make_cameras(timestamp=1000.0):
    image = np.zeros((480, 640, 3), dtype=np.uint8)
    return {
        "external": CameraFrame(image=image, timestamp=timestamp),
        "wrist": CameraFrame(image=image.copy(), timestamp=timestamp),
    }


def test_envelope_from_stats_applies_margins():
    limits = infer.envelope_from_stats(make_stats())
    assert limits[0][0] == pytest.approx(0.688 - 0.05)
    assert limits[0][1] == pytest.approx(1.935 + 0.05)
    assert limits[6][0] == pytest.approx(0.013 - 0.005)
    assert limits[6][1] == pytest.approx(0.073 + 0.005)


def test_intersect_limits_takes_intersection():
    limits = infer.intersect_limits(
        infer.envelope_from_stats(make_stats()), infer.mechanical_limits()
    )
    # 夹爪包络上限 0.078 m 超过机械 0.068 m，必须被压下来
    assert limits[6][1] == pytest.approx(0.068)
    # 包络比机械限位紧时取包络
    assert limits[0][0] == pytest.approx(0.638)
    # j3 的紧边界在上侧（-0.492 rad）
    assert limits[2][1] == pytest.approx(-0.492)


def test_intersect_limits_rejects_disjoint():
    with pytest.raises(infer.ConfigError):
        infer.intersect_limits([(3.0, 4.0)] * 7, infer.mechanical_limits())


def test_clamp_limits_counts_hits():
    limits = [(0.0, 1.0)] * 6 + [(0.0, 0.068)]
    values = [-0.5, 0.5, 2.0, 0.5, 0.5, 0.5, 0.1]
    clamped, hits = infer.clamp_limits(values, limits)
    assert hits == 3
    assert clamped[0] == pytest.approx(0.0)
    assert clamped[2] == pytest.approx(1.0)
    assert clamped[6] == pytest.approx(0.068)


def test_limit_step_caps_joint_and_gripper():
    base = [0.0] * 6 + [0.01]
    target = [0.2, -0.2, 0.01, 0.0, 0.0, 0.0, 0.05]
    limited, hits = infer.limit_step(target, base)
    assert hits == 3
    assert limited[0] == pytest.approx(0.05)
    assert limited[1] == pytest.approx(-0.05)
    assert limited[2] == pytest.approx(0.01)
    assert limited[6] == pytest.approx(0.02)


def test_limit_step_does_not_flag_within_cap():
    limited, hits = infer.limit_step([0.01] * 7, [0.0] * 7)
    assert hits == 0
    assert limited[0] == pytest.approx(0.01)


def test_overlap_stream_matches_state_stream():
    arm = make_arm()
    stream = infer.overlap_stream(arm)
    assert stream.joints == arm.state_joints
    assert stream.gripper == pytest.approx(61300.0)
    assert stream.joint_timestamp == pytest.approx(1000.0)
    assert stream.joint_hz == pytest.approx(200.0)


def test_idle_stream_freezes_values_and_zeroes_hz():
    frozen = infer.overlap_stream(make_arm())
    stream = infer.idle_stream(frozen, start=500.0)
    assert stream.joints == frozen.joints
    assert stream.joint_hz == 0.0
    assert stream.gripper_hz == 0.0
    assert stream.joint_timestamp == pytest.approx(500.0)
    assert stream.gripper_timestamp == pytest.approx(500.0)


def test_command_stream_uses_last_command():
    stream = infer.command_stream([0.1] * 6 + [0.05], sent_at=900.0, hz=29.5)
    assert stream.joints == pytest.approx([0.1] * 6)
    assert stream.gripper == pytest.approx(0.05)
    assert stream.joint_hz == pytest.approx(29.5)
    assert stream.gripper_hz == pytest.approx(29.5)
    assert stream.joint_timestamp == pytest.approx(900.0)


def test_build_observation_has_all_eight_keys():
    arm = make_arm()
    cameras = make_cameras()
    stream = infer.overlap_stream(arm)
    observation, state_age, camera_age = infer.build_observation(
        arm, cameras, stream, now_unix=1000.002, episode_elapsed=0.0
    )
    assert set(observation) == set(infer.OBS_KEYS)
    assert observation["observation.state"].shape == (7,)
    assert observation["observation.state"].dtype == np.float32
    assert observation["observation.state"][0] == pytest.approx(np.deg2rad(82.6))
    assert observation["observation.state_raw"].shape == (7,)
    assert observation["observation.state_raw"][6] == pytest.approx(61300.0)
    assert observation["observation.stream_age_s"].shape == (4,)
    assert observation["observation.camera_age_s"].shape == (2,)
    assert observation["observation.stream_hz"].shape == (4,)
    assert observation["observation.host_time_s"].shape == (2,)
    assert observation["observation.host_time_s"].dtype == np.float64
    assert observation["observation.host_time_s"][1] == pytest.approx(0.0)
    assert observation["observation.images.external"] is cameras["external"].image
    assert observation["observation.images.external"].shape == (480, 640, 3)
    assert observation["observation.images.external"].dtype == np.uint8
    assert state_age == pytest.approx(0.002, abs=1e-6)
    assert camera_age == pytest.approx(0.002, abs=1e-6)


def test_build_observation_reports_stale_state():
    arm = make_arm()
    _, state_age, _ = infer.build_observation(
        arm, make_cameras(), infer.overlap_stream(arm), now_unix=1000.5, episode_elapsed=0.0
    )
    assert state_age > infer.STATE_TIMEOUT_S


def write_checkpoint(root: Path, keys):
    root.mkdir(parents=True, exist_ok=True)
    features = {}
    for key in keys:
        shape = [3, 480, 640] if key.startswith("observation.images.") else [7]
        features[key] = {"shape": shape, "dtype": "float32"}
    (root / "config.json").write_text(
        json.dumps(
            {
                "input_features": features,
                "output_features": {"action": {"shape": [7], "dtype": "float32"}},
                "chunk_size": 50,
                "n_action_steps": 5,
            }
        ),
        encoding="utf-8",
    )


def test_check_contract_accepts_full_contract(tmp_path):
    write_checkpoint(tmp_path / "ck", infer.OBS_KEYS)
    assert infer.check_contract(tmp_path / "ck") == []


def test_check_contract_flags_missing_input(tmp_path):
    write_checkpoint(tmp_path / "ck", infer.OBS_KEYS[:-1])
    problems = infer.check_contract(tmp_path / "ck")
    assert any("observation.images.wrist" in item for item in problems)


def test_resolve_dataset_root_reads_train_config(tmp_path):
    dataset = tmp_path / "ds"
    (dataset / "meta").mkdir(parents=True)
    (dataset / "meta" / "stats.json").write_text(
        json.dumps({"action": {"min": [0.0] * 7, "max": [0.1] * 7}}), encoding="utf-8"
    )
    checkpoint = tmp_path / "ck"
    checkpoint.mkdir()
    (checkpoint / "train_config.json").write_text(
        json.dumps({"dataset": {"root": str(dataset)}}), encoding="utf-8"
    )
    assert infer.resolve_dataset_root(checkpoint, None) == dataset.resolve()


def test_resolve_dataset_root_requires_stats(tmp_path):
    checkpoint = tmp_path / "ck"
    checkpoint.mkdir()
    (checkpoint / "train_config.json").write_text(
        json.dumps({"dataset": {"root": str(tmp_path / "missing")}}), encoding="utf-8"
    )
    with pytest.raises(infer.ConfigError):
        infer.resolve_dataset_root(checkpoint, None)


def test_action_statistics_reports_per_dim_bounds():
    stats = infer.action_statistics([[0.0] * 7, [1.0] * 7, [2.0] * 7])
    assert stats["steps"] == 3
    assert stats["min"] == [0.0] * 7
    assert stats["max"] == [2.0] * 7
    assert stats["mean"] == [1.0] * 7
    assert stats["std"] == [pytest.approx(0.8165, abs=1e-4)] * 7
    assert stats["outside_q01_q99"] is None


def test_action_statistics_counts_outside_band():
    band = {"q01": [0.5] * 7, "q99": [1.5] * 7}
    stats = infer.action_statistics([[0.0] * 7, [1.0] * 7, [2.0] * 7], band)
    assert stats["outside_q01_q99"] == [2] * 7


class FakeSource:
    """只返回固定年龄的一帧，用来测 stale 判据。"""

    def __init__(self, age=0.0):
        self.age = age

    def read(self):
        now = time.time()
        return make_arm(
            state_joint_timestamp=now - self.age, state_gripper_timestamp=now - self.age
        )


class FakeGrabber:
    """first_delay 模拟"第一帧相机要等抓帧线程起来"。"""

    def __init__(self, first_delay=0.0):
        self.first_delay = first_delay
        self.calls = 0

    def latest(self, timeout=1.0):
        self.calls += 1
        if self.calls == 1 and self.first_delay:
            time.sleep(self.first_delay)
        return CameraFrame(
            image=np.zeros((480, 640, 3), dtype=np.uint8), timestamp=time.time()
        )

    def close(self):
        pass


class FakePolicy:
    def reset(self):
        pass


def run_shadow_episode(tmp_path, monkeypatch, source_age=0.0, first_delay=0.0, window=2):
    monkeypatch.setattr(infer, "predict", lambda *args, **kwargs: (np.zeros(7), 1.0, True))
    args = infer.parse_args(
        [
            "--checkpoint", "x",
            "--external-camera", "a",
            "--wrist-camera", "b",
            "--seconds", "0.2",
            "--fps", "30",
            "--no-label",
        ]
    )
    limits = [(0.0, 1.0)] * 6 + [(0.0, 0.068)]
    jsonl = (tmp_path / "infer.jsonl").open("w", encoding="utf-8")
    session = infer.Session(
        args=args,
        policy=FakePolicy(),
        pre=None,
        post=None,
        device=None,
        limits=limits,
        source=FakeSource(source_age),
        arm=None,
        grabbers={"external": FakeGrabber(first_delay), "wrist": FakeGrabber()},
        jsonl=jsonl,
        run_dir=tmp_path,
        window=window,
    )
    try:
        return infer.run_episode(session, 0, None)
    finally:
        jsonl.close()


def test_first_slow_camera_does_not_look_stale(tmp_path, monkeypatch):
    """相机第一帧慢 0.2 s，不能把等待算进 state age（否则第一步就假 stale）。"""
    result = run_shadow_episode(tmp_path, monkeypatch, first_delay=0.2)
    assert result["stop_reason"] == "done"
    assert result["steps"] == 6
    assert result["stop_detail"] is None


def test_really_stale_state_still_stops(tmp_path, monkeypatch):
    result = run_shadow_episode(tmp_path, monkeypatch, source_age=0.5)
    assert result["stop_reason"] == "stale"
    assert result["steps"] == 0
    assert result["stop_detail"]["state_age"] > infer.STATE_TIMEOUT_S


class FakeHzSource(FakeSource):
    """固定帧率的源，用来测「帧率没稳住先别开跑」。"""

    def __init__(self, hz):
        super().__init__(age=0.0)
        self.hz = hz

    def read(self):
        frame = super().read()
        return RawArmFrame(**{**frame.__dict__, "state_joint_hz": self.hz, "state_gripper_hz": self.hz})


def test_wait_fresh_state_rejects_unstable_hz():
    """刚连上时 SDK 帧率估计会读出 10/0 Hz，不能拿来当观测。"""
    ok, frame = infer.wait_fresh_state(FakeHzSource(10.0), timeout=0.1)
    assert ok is False
    assert frame.state_joint_hz == 10.0


def test_wait_fresh_state_accepts_healthy_stream():
    ok, frame = infer.wait_fresh_state(FakeHzSource(200.0), timeout=0.5)
    assert ok is True
    assert frame.state_joint_hz == 200.0


INFER_SH = Path(__file__).resolve().parents[1] / "scripts" / "run" / "infer.sh"


def test_infer_sh_help_works():
    result = subprocess.run(
        ["bash", str(INFER_SH), "--help"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0
    assert "--action-stream" in result.stdout


def test_infer_sh_passes_all_args_through():
    """选项校验只在 argparse 一处：bash 不维护白名单。

    失败=又加了白名单常量（曾把 --action-stream 当未知参数，脚本 0.05 s 就退出）。
    """
    text = INFER_SH.read_text(encoding="utf-8")
    assert 'ARGS+=("$@")' in text
    assert "VALUE_OPTS" not in text


def test_first_chunk_and_hit_positions_are_reported(tmp_path, monkeypatch):
    """影子只判第一个 chunk；限幅触发位置要能看出集中在块首。"""
    result = run_shadow_episode(tmp_path, monkeypatch)
    assert result["first_chunk"]["steps"] == 2
    assert len(result["first_chunk"]["mean"]) == 7
    hits = result["clip"]["hit_positions"]
    assert len(hits) == 2
    assert sum(hits) == result["clip"]["step_steps"]
    assert result["action"]["steps"] == 6


def test_adaptive_speed_fills_the_control_period():
    # 30 Hz、100% = 3.0 rad/s：0.003 rad 正好一个周期走完 → 3%
    assert infer.adaptive_speed(0.003, 1 / 30) == 3
    # 单步限幅上限 0.05 rad → 50%
    assert infer.adaptive_speed(0.05, 1 / 30) == 50
    # 位移太小落到下限，太大夹到上限
    assert infer.adaptive_speed(0.0001, 1 / 30) == 3
    assert infer.adaptive_speed(0.2, 1 / 30) == 100
    # 余量系数与 --speed 上限
    assert infer.adaptive_speed(0.003, 1 / 30, gain=2.0) == 6
    assert infer.adaptive_speed(0.05, 1 / 30, high=20) == 20
