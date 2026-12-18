"""CLI integration tests for the unified `piper-suite` entry point."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import yaml
from lerobot.configs.types import FeatureType, PolicyFeature
from lerobot.datasets.lerobot_dataset import LeRobotDatasetMetadata
from lerobot.policies.act.configuration_act import ACTConfig
from lerobot.policies.factory import make_policy, make_pre_post_processors

from piper_suite.cli.main import main as cli_main
from piper_suite.data.collect import (
    EpisodeWriter,
    SampleSynchronizer,
    append_episode_annotation,
    write_collection_spec,
)
from piper_suite.errors import EXIT_OK, EXIT_USAGE, EXIT_VALIDATION
from piper_suite.hardware.camera import CameraFrame
from piper_suite.hardware.can import RawArmFrame
from piper_suite.specs import IMAGE_EXTERNAL_KEY, IMAGE_WRIST_KEY, STATE_KEY

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_dataset(root: Path, *, episodes: int = 2) -> Path:
    sync = SampleSynchronizer()
    writer = EpisodeWriter.create(
        repo_id="local/cli_ds",
        root=root,
        fps=10,
        external_shape=(64, 64),
        wrist_shape=(64, 64),
        use_videos=False,
    )
    write_collection_spec(
        root,
        {
            "root": str(root),
            "repo_id": "local/cli_ds",
            "task": "pickcube",
            "layout_id": "layout-A",
            "episodes": episodes,
            "goal_sequence": ["left", "right"][:episodes],
            "fps": 10,
        },
    )
    ts = 1_700_000_000.0
    for ep in range(episodes):
        for fr in range(2):
            arm = RawArmFrame(
                state_joints=[0.0] * 6,
                state_gripper=40_000.0,
                action_joints=[0.0] * 6,
                action_gripper=40_000.0,
                state_joint_timestamp=ts + fr * 0.1 - 0.01,
                state_gripper_timestamp=ts + fr * 0.1 - 0.01,
                action_joint_timestamp=ts + fr * 0.1 - 0.02,
                action_gripper_timestamp=ts + fr * 0.1 - 0.02,
                state_joint_hz=200.0,
                state_gripper_hz=200.0,
                action_joint_hz=180.0,
                action_gripper_hz=180.0,
            )
            cams = {
                "external": CameraFrame(np.zeros((64, 64, 3), dtype=np.uint8), ts + fr * 0.1 - 0.01),
                "wrist": CameraFrame(np.zeros((64, 64, 3), dtype=np.uint8), ts + fr * 0.1 - 0.01),
            }
            writer.add(sync.build(arm, cams, ts + fr * 0.1), task="pickcube")
        writer.save_episode()
        append_episode_annotation(
            root,
            ep,
            goal_region="left" if ep == 0 else "right",
            layout_id="layout-A" if ep == 0 else "layout-B",
            task="pickcube",
        )
    writer.finalize()
    return root


def test_cli_check_env_and_config_subcommands() -> None:
    import subprocess
    import sys

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from piper_suite.cli.main import main; "
                "assert main(['--help']) == 0; "
                "heavy = {'torch', 'lerobot', 'cv2', 'piper_sdk', 'pyarrow'}; "
                "loaded = sorted(heavy & set(sys.modules)); "
                "assert not loaded, f'unexpected heavy imports on --help: {loaded}'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    assert cli_main(["--help"]) == EXIT_OK
    assert cli_main(["--version"]) == EXIT_OK
    assert cli_main(["check", "env"]) == EXIT_OK
    assert (
        cli_main(
            [
                "check",
                "config",
                "--machine",
                str(REPO_ROOT / "configs" / "machine.example.toml"),
                "--allow-missing",
            ]
        )
        == EXIT_OK
    )
    assert cli_main(["check", "config", "--machine", "/nonexistent/machine.toml"]) == EXIT_USAGE


def test_cli_data_validate_split_merge_plan_and_promote_dry_run(tmp_path: Path) -> None:
    staging = tmp_path / "captures"
    archive = tmp_path / "archive"
    staging.mkdir()
    archive.mkdir()

    ds1 = _make_dataset(staging / "batch1", episodes=2)
    _make_dataset(staging / "batch2", episodes=1)

    assert cli_main(["check", "dataset", str(ds1), "--expect-episodes", "2"]) == EXIT_OK
    assert cli_main(["check", "dataset", str(ds1), "--expect-episodes", "99"]) == EXIT_VALIDATION
    assert cli_main(["data", "validate", str(ds1)]) == EXIT_OK
    assert cli_main(["data", "split", str(ds1), "--holdout-goal-regions", "right"]) == EXIT_OK
    assert (
        cli_main(
            [
                "data",
                "merge",
                "--out",
                str(archive / "merged"),
                "--plan",
                str(staging / "batch*"),
            ]
        )
        == EXIT_OK
    )
    assert (
        cli_main(
            [
                "data",
                "promote",
                str(ds1),
                "--data-dir",
                str(archive),
                "--data-task-name",
                "pickcube_override",
                "--dry-run",
            ]
        )
        == EXIT_OK
    )


def test_cli_data_record_separates_task_and_data_task_name(tmp_path: Path, capsys) -> None:
    machine_toml = tmp_path / "machine.toml"
    machine_toml.write_text(
        f"""[can]
interface = "can0"

[cameras.external]
path = "/dev/video0"
width = 64
height = 64
fps = 10

[cameras.wrist]
path = "/dev/video2"
width = 64
height = 64
fps = 10

[storage]
data_dir = "{tmp_path / 'archive'}"
captures_dir = "{tmp_path / 'captures'}"
""",
        encoding="utf-8",
    )
    prompt = "Pick up the red cube and place it in the center box"

    bad_yaml = tmp_path / "bad_record.yaml"
    bad_yaml.write_text(
        yaml.safe_dump(
            {
                "mode": "record",
                "task": prompt,
                "layout_id": "RedCube",
                "goal_region": "center",
                "episodes": 2,
                "episode_seconds": 15.0,
                "fps": 30,
            }
        ),
        encoding="utf-8",
    )
    assert (
        cli_main(
            [
                "data",
                "record",
                "--config",
                str(bad_yaml),
                "--machine",
                str(machine_toml),
                "--dry-run",
            ]
        )
        == EXIT_VALIDATION
    )
    capsys.readouterr()

    good_yaml = tmp_path / "good_record.yaml"
    good_yaml.write_text(
        yaml.safe_dump(
            {
                "mode": "record",
                "task": prompt,
                "data_task_name": "PickCube2Box",
                "layout_id": "RedCube",
                "goal_region": "center",
                "episodes": 2,
                "episode_seconds": 15.0,
                "fps": 30,
            }
        ),
        encoding="utf-8",
    )
    assert (
        cli_main(
            [
                "data",
                "record",
                "--config",
                str(good_yaml),
                "--machine",
                str(machine_toml),
                "--dry-run",
            ]
        )
        == EXIT_OK
    )
    plan = json.loads(capsys.readouterr().out)
    assert plan["task"] == prompt
    assert plan["data_task_name"] == "PickCube2Box"
    assert plan["fps"] == 30
    assert plan["episodes"] == 2
    assert Path(plan["root"]).name.endswith("_PickCube2Box_RedCube")
    assert plan["repo_id"].startswith("local/PickCube2Box_")
    assert Path(plan["record_config"]).name == "record_config.yaml"

    assert (
        cli_main(["data", "record", "--config", str(good_yaml), "--task", prompt, "--layout-id", "RedCube"])
        == EXIT_USAGE
    )


def test_cli_train_eval_replay_infer_plan_modes(tmp_path: Path) -> None:
    ds_root = _make_dataset(tmp_path / "ds", episodes=2)
    ds_meta = LeRobotDatasetMetadata("local/cli_ds", root=str(ds_root))

    run_dir = tmp_path / "runs" / "r1"
    ckpt = run_dir / "train_out" / "checkpoints" / "000100" / "pretrained_model"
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
    policy.save_pretrained(ckpt)
    pre.save_pretrained(ckpt)
    post.save_pretrained(ckpt)
    (ckpt / "train_config.json").write_text(
        json.dumps({"dataset": {"root": str(ds_root)}}),
        encoding="utf-8",
    )
    (ckpt.parent.parent / "last").symlink_to("000100")

    train_yaml = tmp_path / "train.yaml"
    train_yaml.write_text(
        yaml.safe_dump(
            {
                "experiment": {
                    "mode": "train",
                    "task_name": "cli_task",
                    "dataset_root": str(ds_root),
                    "output_parent": str(tmp_path / "runs"),
                    "precision": "fp32",
                },
                "policy": {"type": "act", "device": "cpu"},
            }
        ),
        encoding="utf-8",
    )
    eval_yaml = tmp_path / "eval.yaml"
    eval_yaml.write_text(
        yaml.safe_dump(
            {
                "mode": "eval",
                "run": str(run_dir),
                "checkpoint": "latest",
                "dataset_root": str(ds_root),
                "episodes": [1],
                "output_parent": str(tmp_path / "eval_out"),
            }
        ),
        encoding="utf-8",
    )

    assert cli_main(["train", "--config", str(train_yaml), "--plan"]) == EXIT_OK
    assert cli_main(["train-smoke", str(ds_root), "--steps", "10", "--device", "cpu", "--plan"]) == EXIT_OK
    assert cli_main(["train-smoke", "--help"]) == EXIT_OK
    assert cli_main(["eval-offline", "--config", str(eval_yaml), "--plan"]) == EXIT_OK
    assert cli_main(["replay", "--dataset", str(ds_root), "--dry-run"]) == EXIT_OK
    assert (
        cli_main(
            [
                "infer",
                "--checkpoint",
                str(ckpt),
                "--width",
                "64",
                "--height",
                "64",
                "--device",
                "cpu",
                "--plan",
            ]
        )
        == EXIT_OK
    )


def test_cli_check_policy_inspects_contract_without_torch(tmp_path: Path, capsys) -> None:
    import subprocess
    import sys

    step_dir = tmp_path / "000100"
    ckpt = step_dir / "pretrained_model"
    ckpt.mkdir(parents=True)
    (ckpt / "config.json").write_text(
        json.dumps(
            {
                "type": "act",
                "chunk_size": 50,
                "n_action_steps": 50,
                "input_features": {
                    STATE_KEY: {"type": "STATE", "shape": [7]},
                    IMAGE_EXTERNAL_KEY: {"type": "VISUAL", "shape": [3, 64, 64]},
                    IMAGE_WRIST_KEY: {"type": "VISUAL", "shape": [3, 64, 64]},
                },
                "output_features": {
                    "action": {"type": "ACTION", "shape": [7]},
                },
            }
        ),
        encoding="utf-8",
    )

    assert cli_main(["check", "policy", str(step_dir), "--width", "64", "--height", "64"]) == EXIT_OK
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["policy_type"] == "act"
    assert report["chunk_size"] == 50
    assert report["n_action_steps"] == 50
    assert report["output_features"]["action"]["shape"] == [7]

    assert cli_main(["check", "policy", str(ckpt), "--width", "640", "--height", "480"]) == EXIT_VALIDATION
    mismatch_report = json.loads(capsys.readouterr().out)
    assert mismatch_report["ok"] is False
    assert any("不匹配" in issue for issue in mismatch_report["issues"])

    smolvla_ckpt = tmp_path / "smolvla_ckpt"
    smolvla_ckpt.mkdir()
    (smolvla_ckpt / "config.json").write_text(
        json.dumps(
            {
                "type": "smolvla",
                "chunk_size": 50,
                "n_action_steps": 50,
                "max_state_dim": 32,
                "max_action_dim": 32,
                "empty_cameras": 1,
                "resize_imgs_with_padding": [512, 512],
                "input_features": {
                    STATE_KEY: {"type": "STATE", "shape": [7]},
                    "observation.images.camera1": {"type": "VISUAL", "shape": [3, 256, 256]},
                    "observation.images.camera2": {"type": "VISUAL", "shape": [3, 256, 256]},
                    "observation.images.empty_camera_0": {"type": "VISUAL", "shape": [3, 480, 640]},
                },
                "output_features": {
                    "action": {"type": "ACTION", "shape": [7]},
                },
            }
        ),
        encoding="utf-8",
    )
    (smolvla_ckpt / "policy_preprocessor.json").write_text(
        json.dumps(
            {
                "name": "model",
                "steps": [
                    {
                        "registry_name": "rename_observations_processor",
                        "config": {
                            "rename_map": {
                                IMAGE_EXTERNAL_KEY: "observation.images.camera1",
                                IMAGE_WRIST_KEY: "observation.images.camera2",
                            }
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert cli_main(["check", "policy", str(smolvla_ckpt), "--width", "640", "--height", "480"]) == EXIT_OK
    smol_report = json.loads(capsys.readouterr().out)
    assert smol_report["rename_map"][IMAGE_EXTERNAL_KEY] == "observation.images.camera1"

    bad_ckpt = tmp_path / "bad_ckpt"
    bad_ckpt.mkdir()
    (bad_ckpt / "config.json").write_text(
        json.dumps(
            {
                "type": "act",
                "input_features": {
                    STATE_KEY: {"type": "STATE", "shape": [7]},
                    "observation.stream_hz": {"type": "STATE", "shape": [4]},
                    IMAGE_EXTERNAL_KEY: {"type": "VISUAL", "shape": [3, 64, 64]},
                    IMAGE_WRIST_KEY: {"type": "VISUAL", "shape": [3, 64, 64]},
                },
                "output_features": {},
            }
        ),
        encoding="utf-8",
    )
    assert cli_main(["check", "policy", str(bad_ckpt), "--width", "64", "--height", "64"]) == EXIT_VALIDATION
    bad_report = json.loads(capsys.readouterr().out)
    assert any("observation.stream_hz" in issue for issue in bad_report["issues"])
    assert any("action" in issue for issue in bad_report["issues"])

    assert cli_main(["check", "policy", str(tmp_path / "missing_ckpt")]) == EXIT_USAGE

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from piper_suite.cli.main import main; "
                f"rc = main(['check', 'policy', {str(ckpt)!r}, '--width', '64', '--height', '64']); "
                "assert rc == 0; "
                "heavy = {'torch', 'lerobot', 'cv2', 'piper_sdk', 'pyarrow'}; "
                "loaded = sorted(heavy & set(sys.modules)); "
                "assert not loaded, f'unexpected heavy imports: {loaded}'"
            ),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
