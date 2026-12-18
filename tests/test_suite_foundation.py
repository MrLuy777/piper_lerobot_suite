"""Foundation layer tests for piper_suite: specs, errors, config, and CLI skeleton."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

from piper_suite.cli.common import default_machine_path, resolve_machine_config
from piper_suite.cli.main import main as cli_main
from piper_suite.config import (
    load_eval_experiment,
    load_machine_config,
    load_record_experiment,
    load_train_experiment,
    render_lerobot_train_config,
)
from piper_suite.errors import (
    EXIT_INTERRUPT,
    EXIT_RUNTIME,
    EXIT_USAGE,
    EXIT_VALIDATION,
    RuntimeFailure,
    UsageError,
    ValidationError,
    exit_code_for,
)
from piper_suite.specs import (
    ACTION_KEY,
    ARM_DIM,
    GRIPPER_LIMIT_M,
    IMAGE_EXTERNAL_KEY,
    IMAGE_WRIST_KEY,
    STANDARD_FEATURE_KEYS,
    STATE_KEY,
    build_dataset_features,
    mechanical_limits,
    raw_arm_to_si,
    si_to_raw_gripper,
    si_to_raw_joints,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_foundation_modules_do_not_import_heavy_dependencies() -> None:
    """specs, errors, and config must not pull torch, lerobot, cv2, or piper_sdk."""
    code = (
        "import sys; "
        "import piper_suite.specs, piper_suite.errors, piper_suite.config; "
        "heavy = {'torch', 'lerobot', 'cv2', 'piper_sdk'}; "
        "loaded = sorted(heavy & set(sys.modules)); "
        "assert not loaded, f'unexpected heavy imports: {loaded}'"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_specs_unit_conversions_and_roundtrip() -> None:
    joints_deg = [0.0, 90.0, -45.0, 30.0, -15.0, 60.0]
    joints_mdeg = [deg * 1000.0 for deg in joints_deg]
    gripper_um = 42_000.0

    si = raw_arm_to_si(joints_mdeg, gripper_um)
    assert si.shape == (ARM_DIM,)
    assert si.dtype == np.float32
    np.testing.assert_allclose(si[:6], np.deg2rad(joints_deg), atol=1e-5)
    assert math.isclose(float(si[6]), 0.042, abs_tol=1e-6)

    assert si_to_raw_joints(si[:6]) == tuple(round(val) for val in joints_mdeg)
    assert si_to_raw_gripper(float(si[6])) == 42_000

    mech = mechanical_limits()
    assert len(mech) == ARM_DIM
    assert mech[-1] == (0.0, GRIPPER_LIMIT_M)


def test_build_dataset_features_uses_standard_3_way_contract() -> None:
    features = build_dataset_features((480, 640), (720, 1280), use_videos=True)
    assert set(features) == STANDARD_FEATURE_KEYS
    assert features[STATE_KEY]["shape"] == (7,)
    assert features[ACTION_KEY]["shape"] == (7,)
    assert features[IMAGE_EXTERNAL_KEY]["shape"] == (480, 640, 3)
    assert features[IMAGE_WRIST_KEY]["shape"] == (720, 1280, 3)
    assert features[IMAGE_EXTERNAL_KEY]["dtype"] == "video"

    image_features = build_dataset_features((480, 640), use_videos=False)
    assert image_features[IMAGE_EXTERNAL_KEY]["dtype"] == "image"
    assert image_features[IMAGE_WRIST_KEY]["shape"] == (480, 640, 3)


def test_error_exit_code_mapping() -> None:
    assert exit_code_for(RuntimeFailure("hw fail")) == EXIT_RUNTIME
    assert exit_code_for(UsageError("bad arg")) == EXIT_USAGE
    assert exit_code_for(ValidationError("bad schema")) == EXIT_VALIDATION
    assert exit_code_for(KeyboardInterrupt()) == EXIT_INTERRUPT
    assert exit_code_for(RuntimeError("unexpected")) == EXIT_RUNTIME


def test_machine_example_toml_parses_and_supports_independent_cameras() -> None:
    cfg = load_machine_config(REPO_ROOT / "configs" / "machine.example.toml", check_devices=False)
    assert cfg.can_interface == "can0"
    assert cfg.external_camera.fourcc == "MJPG"
    assert cfg.wrist_camera.buffer_size == 1
    assert cfg.data_dir == (REPO_ROOT / "../50_datasets").resolve()
    assert cfg.captures_dir == (REPO_ROOT / "captures").resolve()


def test_machine_config_allows_heterogeneous_camera_params(tmp_path: Path) -> None:
    toml_path = tmp_path / "machine.toml"
    toml_path.write_text(
        """
[can]
interface = "can1"

[cameras.external]
path = "/dev/video0"
width = 1280
height = 720
fps = 30
fourcc = "mjpg"
buffer_size = 2

[cameras.wrist]
path = "/dev/video2"
width = 640
height = 480
fps = 60

[storage]
data_dir = "data"
captures_dir = "captures"
""",
        encoding="utf-8",
    )
    cfg = load_machine_config(toml_path, check_devices=False)
    assert cfg.external_camera.width == 1280
    assert cfg.external_camera.fourcc == "MJPG"
    assert cfg.wrist_camera.width == 640
    assert cfg.wrist_camera.fps == 60
    assert cfg.wrist_camera.fourcc is None


def test_machine_config_rejects_duplicate_camera_paths_and_missing_devices(tmp_path: Path) -> None:
    toml_path = tmp_path / "machine.toml"
    toml_path.write_text(
        """
[can]
interface = "can0"

[cameras.external]
path = "/dev/nonexistent_ext"
width = 640
height = 480
fps = 30

[cameras.wrist]
path = "/dev/nonexistent_ext"
width = 640
height = 480
fps = 30

[storage]
data_dir = "data"
captures_dir = "captures"
""",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="不能相同"):
        load_machine_config(toml_path, check_devices=True)


def _make_dummy_dataset(base: Path, episodes: int = 5) -> Path:
    root = base / "ds"
    (root / "meta").mkdir(parents=True, exist_ok=True)
    (root / "meta" / "info.json").write_text(
        json.dumps({"total_episodes": episodes, "total_frames": episodes * 20, "fps": 10}),
        encoding="utf-8",
    )
    return root


def test_train_experiment_template_validates_with_cli_overrides(tmp_path: Path) -> None:
    ds_root = _make_dummy_dataset(tmp_path, episodes=4)
    out_parent = tmp_path / "runs"
    cfg = load_train_experiment(
        REPO_ROOT / "configs" / "experiments" / "act_example.yaml",
        dataset_root_override=ds_root,
        output_parent_override=out_parent,
    )
    assert cfg.policy_type == "act"
    assert cfg.precision == "auto"

    rendered = render_lerobot_train_config(
        cfg,
        output_dir=out_parent / "run1",
        use_amp=False,
        effective_train_episodes=3,
    )
    assert "experiment" not in rendered
    assert "episodes" not in rendered["dataset"]
    assert rendered["steps"] == 2400
    assert rendered["policy"]["push_to_hub"] is False
    assert rendered["policy"]["use_amp"] is False


def test_train_experiment_uses_lerobot_dataset_split_and_rejects_legacy_holdout(tmp_path: Path) -> None:
    ds_root = _make_dummy_dataset(tmp_path, episodes=6)
    legacy_yaml = tmp_path / "legacy_holdout.yaml"
    legacy_yaml.write_text(
        yaml.safe_dump(
            {
                "experiment": {
                    "mode": "train",
                    "task_name": "cube_diff",
                    "dataset_root": str(ds_root),
                    "output_parent": str(tmp_path / "runs"),
                    "holdout_episodes": [5],
                },
                "policy": {"type": "diffusion", "device": "cuda"},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="未知字段"):
        load_train_experiment(legacy_yaml)

    yaml_path = tmp_path / "diffusion.yaml"
    yaml_path.write_text(
        yaml.safe_dump(
            {
                "experiment": {
                    "mode": "train",
                    "task_name": "cube_diff",
                    "dataset_root": str(ds_root),
                    "output_parent": str(tmp_path / "runs"),
                    "batch_size": 16,
                    "precision": "fp16",
                },
                "dataset": {
                    "episodes": [0, 1, 2, 3, 4],
                    "exclude_episodes": [1],
                    "eval_split": 0.2,
                },
                "policy": {"type": "diffusion", "device": "cuda"},
            }
        ),
        encoding="utf-8",
    )
    cfg = load_train_experiment(yaml_path)
    assert cfg.policy_type == "diffusion"
    assert cfg.precision == "fp16"
    assert cfg.lerobot_config["dataset"]["exclude_episodes"] == [1]
    assert cfg.lerobot_config["dataset"]["eval_split"] == 0.2


def test_train_experiment_supports_smolvla_template_and_pretrained_path(tmp_path: Path) -> None:
    ds_root = _make_dummy_dataset(tmp_path, episodes=4)
    pretrained = tmp_path / "smolvla_base"
    pretrained.mkdir()
    (pretrained / "config.json").write_text(json.dumps({"type": "smolvla"}), encoding="utf-8")

    yaml_path = tmp_path / "smolvla.yaml"
    yaml_path.write_text(
        yaml.safe_dump(
            {
                "experiment": {
                    "mode": "train",
                    "train_task_name": "cube_smolvla",
                    "dataset_root": str(ds_root),
                    "output_parent": str(tmp_path / "runs"),
                    "batch_size": 8,
                    "precision": "bf16",
                },
                "rename_map": {
                    "observation.images.external": "observation.images.camera1",
                    "observation.images.wrist": "observation.images.camera2",
                },
                "policy": {
                    "type": "smolvla",
                    "path": str(pretrained),
                    "device": "cuda",
                    "empty_cameras": 1,
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = load_train_experiment(yaml_path)
    assert cfg.train_task_name == "cube_smolvla"
    assert cfg.policy_type == "smolvla"

    rendered = render_lerobot_train_config(
        cfg,
        output_dir=tmp_path / "runs" / "r1" / "train_out",
        use_amp=True,
    )
    assert "type" not in rendered["policy"]
    assert rendered["policy"]["path"] == str(pretrained)
    assert rendered["rename_map"]["observation.images.external"] == "observation.images.camera1"
    assert rendered["dataset"]["repo_id"] == "cube_smolvla"

    tpl_cfg = load_train_experiment(
        REPO_ROOT / "configs" / "experiments" / "smolvla_example.yaml",
        dataset_root_override=ds_root,
        output_parent_override=tmp_path / "runs",
    )
    assert tpl_cfg.train_task_name == "pickcube_smolvla"


def test_eval_experiment_template_validates_with_overrides(tmp_path: Path) -> None:
    ds_root = _make_dummy_dataset(tmp_path, episodes=4)
    cfg = load_eval_experiment(
        REPO_ROOT / "configs" / "experiments" / "eval_example.yaml",
        run_override=tmp_path / "run_1",
        dataset_root_override=ds_root,
        output_parent_override=tmp_path / "captures",
    )
    assert cfg.episodes == (0,)
    assert cfg.checkpoint == "latest"


def test_cli_help_and_version_exit_zero() -> None:
    assert cli_main(["--help"]) == 0
    assert cli_main([]) == 0
    assert cli_main(["--version"]) == 0
    assert cli_main(["check"]) == EXIT_USAGE


def test_record_experiment_template_and_validation(tmp_path: Path) -> None:
    tpl = load_record_experiment(REPO_ROOT / "configs" / "experiments" / "record_example.yaml")
    assert tpl.data_task_name == "PickCube2Box"
    assert tpl.episodes == 20
    assert tpl.fps == 30
    assert tpl.episode_seconds == 20.0
    assert tpl.goal_sequence == ("center",) * 20
    assert tpl.display_data is None

    seq_yaml = tmp_path / "record_seq.yaml"
    seq_yaml.write_text(
        yaml.safe_dump(
            {
                "mode": "record",
                "task": "pickcube",
                "layout_id": "layout-01",
                "goal_sequence": ["left", "right"],
                "episodes": 2,
                "episode_seconds": 12.0,
                "fps": 30,
            }
        ),
        encoding="utf-8",
    )
    seq_cfg = load_record_experiment(seq_yaml)
    assert seq_cfg.data_task_name == "pickcube"
    assert seq_cfg.goal_sequence == ("left", "right")

    bad_yaml = tmp_path / "bad_record.yaml"
    bad_yaml.write_text(
        yaml.safe_dump(
            {
                "mode": "record",
                "task": "pickcube",
                "layout_id": "layout-01",
                "goal_region": "center",
                "goal_sequence": ["center"],
                "episodes": 1,
                "episode_seconds": 10.0,
                "fps": 30,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="不能同时配置"):
        load_record_experiment(bad_yaml)


def test_resolve_machine_config_finds_repo_root_and_rejects_missing_when_required(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    repo_machine = REPO_ROOT / "configs" / "machine.toml"
    if repo_machine.is_file():
        assert default_machine_path() == repo_machine
    else:
        assert default_machine_path() is None

    import piper_suite.cli.common as cli_common

    monkeypatch.setattr(cli_common, "default_machine_path", lambda: None)
    with pytest.raises(UsageError, match="configs/machine.toml"):
        resolve_machine_config(None, require_config=True)
