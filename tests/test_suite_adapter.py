"""Offline unit tests for piper_suite.adapter (PiperFollower and PolicyRunner)."""

from __future__ import annotations

import importlib.util
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
import torch
from lerobot.configs.types import FeatureType, PolicyFeature
from lerobot.datasets.pipeline_features import hw_to_dataset_features
from lerobot.policies.act.configuration_act import ACTConfig
from lerobot.policies.diffusion.configuration_diffusion import DiffusionConfig
from lerobot.policies.factory import make_policy, make_pre_post_processors
from lerobot.policies.vqbet.configuration_vqbet import VQBeTConfig
from lerobot.robots import Robot, RobotConfig
from lerobot.utils.feature_utils import build_dataset_frame

from piper_suite.adapter.policy import PolicyRunner, resolve_device
from piper_suite.adapter.robot import PiperFollower, PiperFollowerConfig, SafetyConfig
from piper_suite.config.machine import CameraConfig, MachineConfig
from piper_suite.errors import RuntimeFailure
from piper_suite.hardware.camera import CameraFrame
from piper_suite.hardware.can import PiperConnection
from piper_suite.specs import ARM_NAMES, IMAGE_EXTERNAL_KEY, IMAGE_WRIST_KEY, STATE_KEY


def _make_mock_arm(*, state_deg=(0.0, 45.0, -45.0, 0.0, 10.0, 0.0), gripper_mm=30.0):
    now = time.time() - 0.005
    arm = MagicMock()
    arm.GetArmJointMsgs.return_value = SimpleNamespace(
        joint_state=SimpleNamespace(**{f"joint_{i + 1}": deg * 1000.0 for i, deg in enumerate(state_deg)}),
        time_stamp=now,
        Hz=200.0,
    )
    arm.GetArmJointCtrl.return_value = SimpleNamespace(
        joint_ctrl=SimpleNamespace(**{f"joint_{i + 1}": deg * 1000.0 for i, deg in enumerate(state_deg)}),
        time_stamp=now,
        Hz=200.0,
    )
    arm.GetArmGripperMsgs_V3.return_value = SimpleNamespace(
        gripper_state=SimpleNamespace(grippers_val=gripper_mm * 1000.0, mode=0),
        time_stamp=now,
        Hz=200.0,
    )
    arm.GetArmGripperCtrl_V3.return_value = SimpleNamespace(
        gripper_ctrl=SimpleNamespace(grippers_val=gripper_mm * 1000.0, status_code=1),
        time_stamp=now,
        Hz=200.0,
    )
    arm._enabled = False
    arm.GetArmEnableStatus.side_effect = lambda: [arm._enabled] * 6
    arm.EnablePiper.side_effect = lambda: setattr(arm, "_enabled", True)
    arm.DisablePiper.side_effect = lambda: setattr(arm, "_enabled", False)
    return arm


class _FakeGrabber:
    def __init__(self, height: int, width: int, *, age_s: float = 0.01) -> None:
        self.height = height
        self.width = width
        self.age_s = age_s

    def latest(self, timeout_s: float = 1.0, max_stale_s: float | None = None) -> CameraFrame:
        del timeout_s, max_stale_s
        return CameraFrame(
            image=np.zeros((self.height, self.width, 3), dtype=np.uint8),
            timestamp=time.time() - self.age_s,
            seq=1,
        )


def test_piper_follower_registers_and_matches_lerobot_dataset_features(tmp_path) -> None:
    assert RobotConfig.get_choice_class("piper_follower") is PiperFollowerConfig

    machine = MachineConfig(
        can_interface="can0",
        external_camera=CameraConfig("/dev/video0", 640, 480, 30),
        wrist_camera=CameraConfig("/dev/video2", 640, 480, 30),
        data_dir=tmp_path,
        captures_dir=tmp_path,
    )
    cfg = PiperFollowerConfig.from_machine_config(machine, execute=False)
    arm = _make_mock_arm()
    conn = PiperConnection("can0", interface_factory=lambda can_name: arm)
    grabbers = {"external": _FakeGrabber(480, 640), "wrist": _FakeGrabber(480, 640)}

    robot = PiperFollower(cfg, connection=conn, grabbers=grabbers, sleep=lambda _: None)
    assert isinstance(robot, Robot)

    obs_ds = hw_to_dataset_features(robot.observation_features, "observation")
    act_ds = hw_to_dataset_features(robot.action_features, "action")
    assert set(obs_ds) == {STATE_KEY, IMAGE_EXTERNAL_KEY, IMAGE_WRIST_KEY}
    assert set(act_ds) == {"action"}

    robot.connect()
    try:
        assert arm.EnablePiper.call_count == 0
        obs = robot.get_observation()
        frame = build_dataset_frame(obs_ds, obs, "observation")
        assert frame[STATE_KEY].shape == (7,)
        assert frame[IMAGE_EXTERNAL_KEY].shape == (480, 640, 3)

        with pytest.raises(RuntimeFailure, match="只读模式"):
            robot.send_action({name: 0.0 for name in ARM_NAMES})

        shadow_res = robot.send_vector_action([0.0] * 7)
        assert shadow_res.sent is False
        assert arm.JointCtrl.call_count == 0
    finally:
        robot.disconnect()


def test_piper_follower_execute_mode_enables_clamps_limits_and_holds(tmp_path) -> None:
    machine = MachineConfig(
        can_interface="can0",
        external_camera=CameraConfig("/dev/video0", 640, 480, 30),
        wrist_camera=CameraConfig("/dev/video2", 640, 480, 30),
        data_dir=tmp_path,
        captures_dir=tmp_path,
    )
    limits = [(-1.0, 1.0)] * 6 + [(0.0, 0.06)]
    safety = SafetyConfig(limits=limits, joint_step_rad=0.05, gripper_step_m=0.01, speed=50)
    cfg = PiperFollowerConfig.from_machine_config(machine, execute=True, safety=safety)
    arm = _make_mock_arm(state_deg=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), gripper_mm=20.0)
    conn = PiperConnection("can0", interface_factory=lambda can_name: arm)
    grabbers = {"external": _FakeGrabber(480, 640), "wrist": _FakeGrabber(480, 640)}

    robot = PiperFollower(cfg, connection=conn, grabbers=grabbers, sleep=lambda _: None)
    robot.connect()
    try:
        assert arm._enabled is True
        action = {name: (0.5 if idx == 0 else 0.0) for idx, name in enumerate(ARM_NAMES)}
        action["gripper"] = 0.05
        sent = robot.send_action(action)
        assert sent["joint_1"] == pytest.approx(0.05)
        assert sent["gripper"] == pytest.approx(0.03)
        assert arm.JointCtrl.call_count >= 2
    finally:
        robot.disconnect()


def test_policy_runner_loads_both_act_and_diffusion_without_hardcoding(tmp_path) -> None:
    ds_meta = SimpleNamespace(
        stats={
            STATE_KEY: {
                "mean": np.zeros(7, dtype=np.float32),
                "std": np.ones(7, dtype=np.float32),
                "min": -np.ones(7, dtype=np.float32),
                "max": np.ones(7, dtype=np.float32),
            },
            "action": {
                "mean": np.zeros(7, dtype=np.float32),
                "std": np.ones(7, dtype=np.float32),
                "min": -np.ones(7, dtype=np.float32),
                "max": np.ones(7, dtype=np.float32),
            },
            IMAGE_EXTERNAL_KEY: {
                "mean": np.zeros((3, 1, 1)),
                "std": np.ones((3, 1, 1)),
                "min": np.zeros((3, 1, 1)),
                "max": np.ones((3, 1, 1)),
            },
            IMAGE_WRIST_KEY: {
                "mean": np.zeros((3, 1, 1)),
                "std": np.ones((3, 1, 1)),
                "min": np.zeros((3, 1, 1)),
                "max": np.ones((3, 1, 1)),
            },
        },
        features={
            STATE_KEY: {"dtype": "float32", "shape": (7,), "names": list(ARM_NAMES)},
            "action": {"dtype": "float32", "shape": (7,), "names": list(ARM_NAMES)},
            IMAGE_EXTERNAL_KEY: {"dtype": "video", "shape": (64, 64, 3), "names": ["h", "w", "c"]},
            IMAGE_WRIST_KEY: {"dtype": "video", "shape": (64, 64, 3), "names": ["h", "w", "c"]},
        },
    )
    assert isinstance(ds_meta, object)
    input_fts = {
        STATE_KEY: PolicyFeature(type=FeatureType.STATE, shape=(7,)),
        IMAGE_EXTERNAL_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
        IMAGE_WRIST_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
    }
    output_fts = {"action": PolicyFeature(type=FeatureType.ACTION, shape=(7,))}

    cases: list[tuple[str, object, bool]] = [
        (
            "act",
            ACTConfig(
                device="cpu",
                input_features=input_fts,
                output_features=output_fts,
                chunk_size=4,
                n_action_steps=2,
            ),
            True,
        ),
        (
            "vqbet",
            VQBeTConfig(
                device="cpu",
                input_features={
                    STATE_KEY: input_fts[STATE_KEY],
                    IMAGE_EXTERNAL_KEY: input_fts[IMAGE_EXTERNAL_KEY],
                },
                output_features=output_fts,
                n_action_pred_token=3,
                action_chunk_size=4,
                crop_shape=None,
            ),
            False,
        ),
    ]
    if importlib.util.find_spec("diffusers") is not None:
        cases.append(
            (
                "diffusion",
                DiffusionConfig(
                    device="cpu",
                    input_features=input_fts,
                    output_features=output_fts,
                    n_obs_steps=1,
                    horizon=8,
                    n_action_steps=2,
                    num_inference_steps=2,
                    crop_shape=None,
                ),
                True,
            )
        )

    for name, cfg, two_cams in cases:
        ckpt_dir = tmp_path / name
        used_features = (
            ds_meta.features
            if two_cams
            else {k: v for k, v in ds_meta.features.items() if k != IMAGE_WRIST_KEY}
        )
        meta_stub = SimpleNamespace(stats=ds_meta.stats, features=used_features)
        policy = make_policy(cfg, ds_meta=meta_stub)
        pre, post = make_pre_post_processors(cfg, dataset_stats=ds_meta.stats)
        policy.save_pretrained(ckpt_dir)
        pre.save_pretrained(ckpt_dir)
        post.save_pretrained(ckpt_dir)

        runner = PolicyRunner.from_pretrained(ckpt_dir, device="cpu", n_action_steps=2)
        assert runner.policy_type == name
        if two_cams:
            assert runner.validate_contract({"external": (64, 64), "wrist": (64, 64)}) == []

        obs = {
            STATE_KEY: np.zeros(7, dtype=np.float32),
            IMAGE_EXTERNAL_KEY: np.zeros((64, 64, 3), dtype=np.uint8),
        }
        if two_cams:
            obs[IMAGE_WRIST_KEY] = np.zeros((64, 64, 3), dtype=np.uint8)
        p0 = runner.predict(obs)
        p1 = runner.predict(obs)
        p2 = runner.predict(obs)
        assert p0.action.shape == (7,)
        assert p0.refilled is True
        if two_cams:
            assert p1.refilled is False
            assert p2.refilled is True


def test_policy_runner_contract_rejects_legacy_8_features(tmp_path) -> None:
    input_fts = {
        STATE_KEY: PolicyFeature(type=FeatureType.STATE, shape=(7,)),
        "observation.stream_hz": PolicyFeature(type=FeatureType.STATE, shape=(4,)),
        IMAGE_EXTERNAL_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 480, 640)),
        IMAGE_WRIST_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 480, 640)),
    }
    output_fts = {"action": PolicyFeature(type=FeatureType.ACTION, shape=(7,))}
    cfg = ACTConfig(device="cpu", input_features=input_fts, output_features=output_fts)
    policy = MagicMock()
    policy.config = cfg
    runner = PolicyRunner(policy, None, None, resolve_device("cpu"))
    problems = runner.validate_contract({"external": (480, 640), "wrist": (480, 640)})
    assert any("observation.stream_hz" in p for p in problems)
    assert isinstance(torch.device("cpu"), torch.device)


def test_piper_follower_adaptive_speed_catches_up_lag_and_fast_gripper(tmp_path) -> None:
    machine = MachineConfig(
        can_interface="can0",
        external_camera=CameraConfig("/dev/video0", 640, 480, 30),
        wrist_camera=CameraConfig("/dev/video2", 640, 480, 30),
        data_dir=tmp_path,
        captures_dir=tmp_path,
    )
    limits = [(-1.0, 1.0)] * 6 + [(0.0, 0.068)]
    safety = SafetyConfig(limits=limits)
    cfg = PiperFollowerConfig.from_machine_config(machine, execute=True, safety=safety)
    arm = _make_mock_arm(state_deg=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), gripper_mm=65.0)
    conn = PiperConnection("can0", interface_factory=lambda can_name: arm)
    grabbers = {"external": _FakeGrabber(480, 640), "wrist": _FakeGrabber(480, 640)}

    robot = PiperFollower(cfg, connection=conn, grabbers=grabbers, sleep=lambda _: None)
    robot.connect()
    try:
        # Advance _last_command near 0.30 rad while physical state stays at 0.0 rad
        robot._last_command = [0.30] + [0.0] * 5 + [0.065]
        res = robot.send_vector_action(
            [0.30] + [0.0] * 5 + [0.065],
            now_s=100.0,
            current_state=[0.0] * 6 + [0.065],
        )
        # Even though cmd_step is 0, tracking lag (0.30 rad) boosts speed to safety.speed (80)
        assert res.speed_pct == 80

        # Gripper closes from 0.065 -> 0.025: tick 0 sends 0.055, and after 0.11s sends 0.025 directly
        r0 = robot.send_vector_action([0.0] * 6 + [0.025], now_s=101.0, current_state=[0.0] * 7)
        assert r0.gripper_sent is True
        for k in range(1, 3):
            rk = robot.send_vector_action([0.0] * 6 + [0.025], now_s=101.0 + k * 0.033, current_state=[0.0] * 7)
            assert rk.gripper_sent is False
        r3 = robot.send_vector_action([0.0] * 6 + [0.025], now_s=101.11, current_state=[0.0] * 7)
        assert r3.gripper_sent is True
        assert arm.GripperCtrl.call_args_list[-1].args[0] == 25_000
    finally:
        robot.disconnect()


def test_policy_runner_enables_temporal_ensemble_override(tmp_path) -> None:
    ds_meta = SimpleNamespace(
        stats={
            STATE_KEY: {"mean": np.zeros(7), "std": np.ones(7), "min": -np.ones(7), "max": np.ones(7)},
            "action": {"mean": np.zeros(7), "std": np.ones(7), "min": -np.ones(7), "max": np.ones(7)},
            IMAGE_EXTERNAL_KEY: {"mean": np.zeros((3, 1, 1)), "std": np.ones((3, 1, 1)), "min": np.zeros((3, 1, 1)), "max": np.ones((3, 1, 1))},
            IMAGE_WRIST_KEY: {"mean": np.zeros((3, 1, 1)), "std": np.ones((3, 1, 1)), "min": np.zeros((3, 1, 1)), "max": np.ones((3, 1, 1))},
        },
        features={
            STATE_KEY: {"dtype": "float32", "shape": (7,), "names": list(ARM_NAMES)},
            "action": {"dtype": "float32", "shape": (7,), "names": list(ARM_NAMES)},
            IMAGE_EXTERNAL_KEY: {"dtype": "video", "shape": (64, 64, 3), "names": ["h", "w", "c"]},
            IMAGE_WRIST_KEY: {"dtype": "video", "shape": (64, 64, 3), "names": ["h", "w", "c"]},
        },
    )
    cfg = ACTConfig(
        device="cpu",
        input_features={
            STATE_KEY: PolicyFeature(type=FeatureType.STATE, shape=(7,)),
            IMAGE_EXTERNAL_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
            IMAGE_WRIST_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
        },
        output_features={"action": PolicyFeature(type=FeatureType.ACTION, shape=(7,))},
        chunk_size=6,
        n_action_steps=5,
    )
    ckpt = tmp_path / "act_ckpt"
    policy = make_policy(cfg, ds_meta=ds_meta)
    pre, post = make_pre_post_processors(cfg, dataset_stats=ds_meta.stats)
    policy.save_pretrained(ckpt)
    pre.save_pretrained(ckpt)
    post.save_pretrained(ckpt)

    runner = PolicyRunner.from_pretrained(ckpt, device="cpu", temporal_ensemble_coeff=0.01)
    assert runner.n_action_steps == 1
    assert hasattr(runner.policy, "temporal_ensembler")
