"""Offline simulation and integration tests for piper_suite.pipeline."""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import cv2
import numpy as np
import pytest
import yaml
from lerobot.configs.types import FeatureType, PolicyFeature
from lerobot.datasets.lerobot_dataset import LeRobotDatasetMetadata
from lerobot.policies.act.configuration_act import ACTConfig
from lerobot.policies.factory import make_policy, make_pre_post_processors

from piper_suite.adapter.policy import PolicyRunner
from piper_suite.adapter.robot import PiperFollower, PiperFollowerConfig
from piper_suite.config.machine import CameraConfig
from piper_suite.data.collect import (
    EpisodeWriter,
    SampleSynchronizer,
    append_episode_annotation,
    write_collection_spec,
)
from piper_suite.errors import ValidationError
from piper_suite.hardware.camera import CameraFrame
from piper_suite.hardware.can import PiperConnection, RawArmFrame
from piper_suite.pipeline.eval_offline import _evaluate_group, run_offline_eval
from piper_suite.pipeline.infer import (
    FAILURE_MODES,
    resolve_control_fps,
    resolve_infer_task,
    run_inference,
)
from piper_suite.pipeline.recorder import AsyncVideoAndLogRecorder
from piper_suite.pipeline.replay import run_replay
from piper_suite.pipeline.train import (
    _run_and_tee,
    resolve_mixed_precision,
    run_smoke_training,
    run_training,
)
from piper_suite.specs import IMAGE_EXTERNAL_KEY, IMAGE_WRIST_KEY, STATE_KEY


def _make_standard_dataset(root: Path, *, episodes: int = 3, frames_per_ep: int = 6, fps: int = 10) -> Path:
    sync = SampleSynchronizer()
    writer = EpisodeWriter.create(
        repo_id="local/pipe_test",
        root=root,
        fps=fps,
        external_shape=(64, 64),
        wrist_shape=(64, 64),
        use_videos=False,
    )
    layouts = ["layout-A", "layout-A", "layout-B"]
    goals = ["left", "center", "right"]
    write_collection_spec(
        root,
        {
            "root": str(root),
            "repo_id": "local/pipe_test",
            "task": "pickcube",
            "layout_id": "layout-A",
            "episodes": episodes,
            "goal_sequence": goals[:episodes],
            "fps": fps,
        },
    )
    t0 = 1_700_000_000.0
    for ep in range(episodes):
        for fr in range(frames_per_ep):
            ts = t0 + ep * 10.0 + fr * 0.1
            arm = RawArmFrame(
                state_joints=[fr * 500.0, 10_000.0, -20_000.0, 0.0, 5_000.0, 0.0],
                state_gripper=40_000.0,
                action_joints=[(fr + 1) * 500.0, 10_000.0, -20_000.0, 0.0, 5_000.0, 0.0],
                action_gripper=40_000.0,
                state_joint_timestamp=ts - 0.01,
                state_gripper_timestamp=ts - 0.01,
                action_joint_timestamp=ts - 0.02,
                action_gripper_timestamp=ts - 0.02,
                state_joint_hz=200.0,
                state_gripper_hz=200.0,
                action_joint_hz=180.0,
                action_gripper_hz=180.0,
            )
            cams = {
                "external": CameraFrame(np.full((64, 64, 3), 50, dtype=np.uint8), ts - 0.01),
                "wrist": CameraFrame(np.full((64, 64, 3), 90, dtype=np.uint8), ts - 0.015),
            }
            writer.add(sync.build(arm, cams, ts), task="pickcube")
        writer.save_episode()
        append_episode_annotation(
            root,
            ep,
            goal_region=goals[ep % len(goals)],
            layout_id=layouts[ep % len(layouts)],
            task="pickcube",
        )
    writer.finalize()
    return root


def _make_mock_robot(
    *,
    execute: bool,
    state_deg=(0.0, 10.0, -20.0, 0.0, 5.0, 0.0),
    gripper_mm=40.0,
):
    now_holder = {"ts": time.time()}
    arm = MagicMock()
    arm.GetArmJointMsgs.side_effect = lambda: SimpleNamespace(
        joint_state=SimpleNamespace(**{f"joint_{i + 1}": deg * 1000.0 for i, deg in enumerate(state_deg)}),
        time_stamp=time.time() - 0.005,
        Hz=200.0,
    )
    arm.GetArmJointCtrl.side_effect = lambda: SimpleNamespace(
        joint_ctrl=SimpleNamespace(**{f"joint_{i + 1}": deg * 1000.0 for i, deg in enumerate(state_deg)}),
        time_stamp=time.time() - 0.005,
        Hz=200.0,
    )
    arm.GetArmGripperMsgs_V3.side_effect = lambda: SimpleNamespace(
        gripper_state=SimpleNamespace(grippers_val=gripper_mm * 1000.0, mode=0),
        time_stamp=time.time() - 0.005,
        Hz=200.0,
    )
    arm.GetArmGripperCtrl_V3.side_effect = lambda: SimpleNamespace(
        gripper_ctrl=SimpleNamespace(grippers_val=gripper_mm * 1000.0, status_code=1),
        time_stamp=time.time() - 0.005,
        Hz=200.0,
    )
    arm._enabled = execute
    arm.GetArmEnableStatus.side_effect = lambda: [arm._enabled] * 6
    arm.EnablePiper.side_effect = lambda: setattr(arm, "_enabled", True)
    arm.DisablePiper.side_effect = lambda: setattr(arm, "_enabled", False)

    class Grabber:
        def latest(self, timeout_s=1.0, max_stale_s=None):
            del timeout_s, max_stale_s
            now_holder["ts"] = time.time()
            return CameraFrame(np.full((64, 64, 3), 64, dtype=np.uint8), now_holder["ts"] - 0.005, seq=1)

    cfg = PiperFollowerConfig(
        can_interface="can0",
        cameras={
            "external": CameraConfig("/dev/video0", 64, 64, 30),
            "wrist": CameraConfig("/dev/video2", 64, 64, 30),
        },
        execute=execute,
    )
    conn = PiperConnection("can0", interface_factory=lambda can_name: arm)
    return PiperFollower(cfg, connection=conn, grabbers={"external": Grabber(), "wrist": Grabber()}, sleep=lambda _: None), arm


def test_resolve_mixed_precision_avoids_hardcoded_bf16() -> None:
    assert resolve_mixed_precision("auto", "cpu", cuda_available=False, bf16_supported=False) == (None, False)
    assert resolve_mixed_precision("auto", "cuda", cuda_available=True, bf16_supported=False) == ("fp16", True)
    assert resolve_mixed_precision("auto", "cuda", cuda_available=True, bf16_supported=True) == ("bf16", True)
    assert resolve_mixed_precision("fp32", "cuda", cuda_available=True, bf16_supported=True) == (None, False)
    with pytest.raises(ValidationError, match="bf16"):
        resolve_mixed_precision("bf16", "cpu", cuda_available=False, bf16_supported=False)


def test_train_pipeline_renders_split_respects_precision_and_writes_manifest(tmp_path: Path) -> None:
    ds_root = _make_standard_dataset(tmp_path / "ds", episodes=3, frames_per_ep=4, fps=10)
    runs_dir = tmp_path / "runs"
    cfg_path = tmp_path / "train.yaml"
    raw_yaml = "# keep original comments\n" + yaml.safe_dump(
        {
            "experiment": {
                "mode": "train",
                "task_name": "cube_test",
                "dataset_root": str(ds_root),
                "output_parent": str(runs_dir),
                "steps": 100,
                "batch_size": 4,
                "precision": "fp32",
            },
            "dataset": {
                "exclude_episodes": [2],
                "eval_split": 0.5,
            },
            "eval_steps": 50,
            "policy": {"type": "act", "device": "cpu"},
        }
    )
    cfg_path.write_text(raw_yaml, encoding="utf-8")

    seen_env: dict[str, str] = {}

    def fake_trainer(resolved_path: Path, env: dict[str, str], log_path: Path) -> int:
        seen_env.update(env)
        rendered = yaml.safe_load(resolved_path.read_text(encoding="utf-8"))
        assert rendered["dataset"]["exclude_episodes"] == [2]
        assert rendered["dataset"]["eval_split"] == 0.5
        assert rendered["eval_steps"] == 50
        assert rendered["policy"]["use_amp"] is False
        log_path.write_text("ok\n", encoding="utf-8")
        return 0

    manifest = run_training(cfg_path, trainer_fn=fake_trainer)
    assert "ACCELERATE_MIXED_PRECISION" not in seen_env
    assert manifest["dataset"]["train_episodes"] == [0]
    assert manifest["dataset"]["eval_episodes"] == [1]
    assert manifest["dataset"]["exclude_episodes"] == [2]
    assert manifest["dataset"]["eval_split"] == 0.5
    assert manifest["train"]["precision"] == "fp32"
    out_dir = Path(manifest["output_dir"])
    assert (out_dir / "train_manifest.json").is_file()
    copied_cfg = out_dir / "experiment_config.yaml"
    assert copied_cfg.is_file()
    assert copied_cfg.read_text(encoding="utf-8") == raw_yaml
    assert manifest["experiment_config"] == str(copied_cfg)


def test_eval_offline_caches_dataset_and_outputs_diagnostic_metrics(tmp_path: Path) -> None:
    ds_root = _make_standard_dataset(tmp_path / "ds", episodes=3, frames_per_ep=6, fps=10)
    ds_meta = LeRobotDatasetMetadata("local/pipe_test", root=str(ds_root))

    run_dir = tmp_path / "run_act"
    ckpt_root = run_dir / "train_out" / "checkpoints"
    input_fts = {
        STATE_KEY: PolicyFeature(type=FeatureType.STATE, shape=(7,)),
        IMAGE_EXTERNAL_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
        IMAGE_WRIST_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
    }
    output_fts = {"action": PolicyFeature(type=FeatureType.ACTION, shape=(7,))}
    policy_cfg = ACTConfig(
        device="cpu",
        input_features=input_fts,
        output_features=output_fts,
        chunk_size=4,
        n_action_steps=2,
    )
    for step in (100, 200):
        pretrained = ckpt_root / f"{step:06d}" / "pretrained_model"
        policy = make_policy(policy_cfg, ds_meta=ds_meta)
        pre, post = make_pre_post_processors(policy_cfg, dataset_stats=ds_meta.stats)
        policy.save_pretrained(pretrained)
        pre.save_pretrained(pretrained)
        post.save_pretrained(pretrained)
    (run_dir / "train_manifest.json").write_text(
        json.dumps({"dataset": {"train_episodes": [0, 1]}}),
        encoding="utf-8",
    )

    eval_cfg = tmp_path / "eval.yaml"
    eval_cfg.write_text(
        yaml.safe_dump(
            {
                "mode": "eval",
                "run": str(run_dir),
                "checkpoint": "all",
                "dataset_root": str(ds_root),
                "episodes": [2],
                "train_episodes": [],
                "allow_train_episodes": False,
                "output_parent": str(tmp_path / "eval_out"),
            }
        ),
        encoding="utf-8",
    )

    payload = run_offline_eval(eval_cfg, device="cpu", batch_size=2)
    assert payload["dataset_loads"] == 1  # P2-4.2: dataset reused across both checkpoints
    assert len(payload["results"]) == 2
    loss_info = payload["results"][0]["loss"]
    assert set(loss_info["per_dim_l1"]) == {"joint_1", "joint_2", "joint_3", "joint_4", "joint_5", "joint_6", "gripper"}
    assert len(loss_info["chunk_step_l1"]) == 4
    assert "action_smoothness" in loss_info
    assert Path(payload["metrics_path"]).is_file()


def test_async_recorder_writes_jsonl_and_video(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "steps.jsonl"
    video_path = tmp_path / "side_by_side.mp4"
    rec = AsyncVideoAndLogRecorder(jsonl_path=jsonl_path, video_path=video_path, video_fps=10.0)
    for i in range(4):
        rec.submit(
            {"i": i},
            frames={
                "external": CameraFrame(np.full((64, 64, 3), i * 20, dtype=np.uint8), 10.0 + i * 0.1),
                "wrist": CameraFrame(np.full((64, 64, 3), 255 - i * 20, dtype=np.uint8), 10.0 + i * 0.1),
            },
        )
    rec.close()
    assert rec.written_rows == 4
    assert rec.written_frames == 4
    assert len(jsonl_path.read_text(encoding="utf-8").splitlines()) == 4
    cap = cv2.VideoCapture(str(video_path))
    assert cap.isOpened()
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == 4
    cap.release()


def test_replay_validates_start_pose_and_records_tracking_error(tmp_path: Path) -> None:
    ds_root = _make_standard_dataset(tmp_path / "ds", episodes=1, frames_per_ep=4, fps=10)

    far_robot, _ = _make_mock_robot(execute=True, state_deg=(45.0, 10.0, -20.0, 0.0, 5.0, 0.0))
    with pytest.raises(ValidationError, match="起播姿态偏差过大"):
        run_replay(far_robot, ds_root, episode=0, run_dir=tmp_path / "r_fail", sleep=lambda _: None)

    robot, arm = _make_mock_robot(execute=True, state_deg=(0.0, 10.0, -20.0, 0.0, 5.0, 0.0))
    res = run_replay(robot, ds_root, episode=0, run_dir=tmp_path / "r_ok", sleep=lambda _: None)
    assert res["steps"] == 4
    assert res["fps"] == 10.0
    assert (tmp_path / "r_ok" / "replay.jsonl").is_file()
    assert Path(res["metrics_path"]).is_file()
    assert arm.JointCtrl.call_count >= 4


def test_infer_inherits_dataset_fps_records_async_video_and_evaluates_failure_modes(tmp_path: Path) -> None:
    ds_root = _make_standard_dataset(tmp_path / "ds", episodes=1, frames_per_ep=4, fps=10)
    ds_meta = LeRobotDatasetMetadata("local/pipe_test", root=str(ds_root))
    assert resolve_control_fps(None, ds_root) == 10.0  # P2-5.2

    ckpt_dir = tmp_path / "ckpt" / "pretrained_model"
    cfg = ACTConfig(
        device="cpu",
        input_features={
            STATE_KEY: PolicyFeature(type=FeatureType.STATE, shape=(7,)),
            IMAGE_EXTERNAL_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
            IMAGE_WRIST_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
        },
        output_features={"action": PolicyFeature(type=FeatureType.ACTION, shape=(7,))},
        chunk_size=4,
        n_action_steps=2,
    )
    policy = make_policy(cfg, ds_meta=ds_meta)
    pre, post = make_pre_post_processors(cfg, dataset_stats=ds_meta.stats)
    policy.save_pretrained(ckpt_dir)
    pre.save_pretrained(ckpt_dir)
    post.save_pretrained(ckpt_dir)
    (ckpt_dir / "train_config.json").write_text(
        json.dumps({"dataset": {"root": str(ds_root)}}),
        encoding="utf-8",
    )

    robot, _ = _make_mock_robot(execute=False)

    def labeler(ep: int, stop_reason: str):
        del stop_reason
        return (False, "抓空") if ep == 0 else (True, None)

    summary = run_inference(
        robot,
        ckpt_dir,
        episodes=2,
        seconds=0.3,
        device="cpu",
        record_video=True,
        run_dir=tmp_path / "infer_run",
        layout="layout-A",
        operator="tester",
        episode_labeler=labeler,
        sleep=lambda _: None,
    )
    assert summary["fps"] == 10.0  # inherited from dataset meta/info.json
    assert summary["success_rate"] == 0.5
    assert (tmp_path / "infer_run" / "episode0.mp4").is_file()
    metrics = json.loads(Path(summary["metrics_path"]).read_text(encoding="utf-8"))
    assert metrics["successes"] == 1
    assert set(metrics["failure_modes"]) == set(FAILURE_MODES)
    assert metrics["failure_modes"]["抓空"] == 1


def test_run_smoke_training_builds_command_and_invokes_trainer(tmp_path: Path) -> None:
    ds_root = _make_standard_dataset(tmp_path / "ds", episodes=1, frames_per_ep=4, fps=10)
    out_dir = tmp_path / "smoke_out"

    default_plan = run_smoke_training(ds_root, steps=10, device="cpu", plan_only=True)
    assert Path(default_plan["output_dir"]).parent == Path("runs").resolve()

    plan = run_smoke_training(ds_root, steps=10, device="cpu", output_dir=out_dir, plan_only=True)
    assert plan["plan_only"] is True
    assert "--steps=10" in plan["command"]
    assert f"--dataset.root={ds_root.resolve()}" in plan["command"]

    seen_cmd: list[str] = []

    def fake_trainer(cmd: list[str], env: dict[str, str]) -> int:
        assert "PYTHONPATH" not in env
        seen_cmd.extend(cmd)
        return 0

    res = run_smoke_training(
        ds_root,
        steps=15,
        device="cpu",
        batch_size=2,
        output_dir=out_dir,
        trainer_fn=fake_trainer,
    )
    assert res["exit_code"] == 0
    assert "--steps=15" in seen_cmd
    assert "--batch_size=2" in seen_cmd
    assert f"--output_dir={out_dir / 'train_out'}" in seen_cmd
    assert (out_dir / "smoke_manifest.json").is_file()


def test_run_and_tee_streams_progress_and_writes_log(tmp_path: Path, capsys) -> None:
    import os
    import sys

    log_path = tmp_path / "train.log"
    rc = _run_and_tee(
        [
            sys.executable,
            "-c",
            r"import sys; sys.stdout.write('\rTraining: 10%\rTraining: 100%\n'); sys.stderr.write('done\n')",
        ],
        dict(os.environ),
        log_path,
    )
    assert rc == 0
    captured = capsys.readouterr().out
    saved = log_path.read_bytes().decode("utf-8")
    assert "Training: 10%" in captured and "done" in captured
    assert saved == captured


def test_policy_runner_and_eval_and_infer_support_smolvla_rename_map_and_task(tmp_path: Path) -> None:
    import torch

    ds_root = _make_standard_dataset(tmp_path / "ds", episodes=1, frames_per_ep=4, fps=10)
    pre_step = SimpleNamespace(
        rename_map={
            IMAGE_EXTERNAL_KEY: "observation.images.camera1",
            IMAGE_WRIST_KEY: "observation.images.camera2",
        },
        tokenizer_name="local/smolvlm2",
    )
    fake_cfg = SimpleNamespace(
        type="smolvla",
        chunk_size=4,
        n_action_steps=2,
        max_state_dim=32,
        empty_cameras=1,
        resize_imgs_with_padding=(512, 512),
        input_features={
            STATE_KEY: PolicyFeature(type=FeatureType.STATE, shape=(6,)),
            "observation.images.camera1": PolicyFeature(type=FeatureType.VISUAL, shape=(3, 256, 256)),
            "observation.images.camera2": PolicyFeature(type=FeatureType.VISUAL, shape=(3, 256, 256)),
            "observation.images.camera3": PolicyFeature(type=FeatureType.VISUAL, shape=(3, 256, 256)),
            "observation.images.empty_camera_0": PolicyFeature(type=FeatureType.VISUAL, shape=(3, 480, 640)),
        },
    )
    fake_policy = SimpleNamespace(
        config=fake_cfg,
        reset=lambda: None,
        predict_action_chunk=lambda batch: batch["action"],
    )
    seen_raw: list[dict] = []

    def fake_pre(raw):
        seen_raw.append(raw)
        return raw

    runner = PolicyRunner(
        fake_policy,
        SimpleNamespace(steps=[pre_step], __call__=lambda _self, x: fake_pre(x)),
        lambda x: x,
        torch.device("cpu"),
    )
    runner.preprocessor = fake_pre
    # Restore steps attribute on a callable wrapper so rename_map & uses_language_task work
    class _Pre:
        def __init__(self) -> None:
            self.steps = [pre_step]

        def __call__(self, raw):
            return fake_pre(raw)

    runner.preprocessor = _Pre()
    assert runner.uses_language_task is True
    assert runner.validate_contract({"external": (480, 640), "wrist": (480, 640)}) == []

    fake_cfg.input_features["observation.state_raw"] = PolicyFeature(type=FeatureType.STATE, shape=(7,))
    assert any("非标准输入特征" in msg for msg in runner.validate_contract())
    del fake_cfg.input_features["observation.state_raw"]

    assert resolve_infer_task(None, ds_root, runner) == "pickcube"
    assert resolve_infer_task("Pick the red cube", ds_root, runner) == "Pick the red cube"

    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    ds = LeRobotDataset("local/pipe_test", root=str(ds_root), delta_timestamps={"action": [0.0, 0.1, 0.2, 0.3]})
    eval_res = _evaluate_group(runner, ds, (0,), batch_size=2, check_roundtrip=False)
    assert eval_res["mean"] == 0.0
    assert seen_raw and seen_raw[0]["task"] == ["pickcube", "pickcube"]
    assert IMAGE_EXTERNAL_KEY in seen_raw[0] and "observation.images.camera3" not in seen_raw[0]


def test_infer_writes_summary_and_metrics_on_keyboard_interrupt(tmp_path: Path) -> None:
    ds_root = _make_standard_dataset(tmp_path / "ds", episodes=1, frames_per_ep=4, fps=10)
    ds_meta = LeRobotDatasetMetadata("local/pipe_test", root=str(ds_root))

    ckpt_dir = tmp_path / "ckpt" / "pretrained_model"
    cfg = ACTConfig(
        device="cpu",
        input_features={
            STATE_KEY: PolicyFeature(type=FeatureType.STATE, shape=(7,)),
            IMAGE_EXTERNAL_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
            IMAGE_WRIST_KEY: PolicyFeature(type=FeatureType.VISUAL, shape=(3, 64, 64)),
        },
        output_features={"action": PolicyFeature(type=FeatureType.ACTION, shape=(7,))},
        chunk_size=4,
        n_action_steps=2,
    )
    policy = make_policy(cfg, ds_meta=ds_meta)
    pre, post = make_pre_post_processors(cfg, dataset_stats=ds_meta.stats)
    policy.save_pretrained(ckpt_dir)
    pre.save_pretrained(ckpt_dir)
    post.save_pretrained(ckpt_dir)
    (ckpt_dir / "train_config.json").write_text(
        json.dumps({"dataset": {"root": str(ds_root)}}),
        encoding="utf-8",
    )

    robot, _ = _make_mock_robot(execute=False)
    calls = {"n": 0}
    orig_get = robot.get_observation_bundle

    def interrupt_on_third():
        calls["n"] += 1
        if calls["n"] >= 3:
            raise KeyboardInterrupt
        return orig_get()

    robot.get_observation_bundle = interrupt_on_third  # type: ignore[method-assign]
    run_dir = tmp_path / "infer_int"
    with pytest.raises(KeyboardInterrupt):
        run_inference(
            robot,
            ckpt_dir,
            episodes=1,
            seconds=2.0,
            device="cpu",
            run_dir=run_dir,
            sleep=lambda _: None,
        )

    summary = json.loads((run_dir / "infer_summary.json").read_text(encoding="utf-8"))
    assert summary["stop_reason"] == "interrupt"
    assert summary["episodes"][0]["steps"] == 2
    assert (run_dir / "metrics.json").is_file()
