"""Regression tests for thin script wrappers and migrated edge-case contracts."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import torch

from piper_suite.data.collect import SampleSynchronizer
from piper_suite.data.validate import validate_dataset
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.camera import CameraFrame
from piper_suite.hardware.can import RawArmFrame
from piper_suite.pipeline.eval_offline import masked_chunk_l1, resolve_checkpoints
from piper_suite.specs import ACTION_KEY, STATE_KEY

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "script_rel",
    [
        "scripts/setup.sh",
        "scripts/check/env.sh",
        "scripts/check/config.sh",
        "scripts/check/can.sh",
        "scripts/check/camera.sh",
        "scripts/check/camera_ref_register.sh",
        "scripts/check/camera_ref_check.sh",
        "scripts/check/state.sh",
        "scripts/check/probe.sh",
        "scripts/check/dataset.sh",
        "scripts/check/record.sh",
        "scripts/check/devices.sh",
        "scripts/run/pose.sh",
        "scripts/run/record.sh",
        "scripts/run/promote.sh",
        "scripts/run/relabel.sh",
        "scripts/run/merge.sh",
        "scripts/run/train_act.sh",
        "scripts/run/train_smolvla.sh",
        "scripts/run/train_smoke.sh",
        "scripts/run/eval_offline.sh",
        "scripts/run/replay.sh",
        "scripts/run/infer.sh",
    ],
)
def test_thin_shell_wrappers_help_work_and_never_bind_pytest(script_rel: str) -> None:
    """Thin wrappers must support --help and runtime check/*.sh must never run pytest (P1-3)."""
    path = REPO_ROOT / script_rel
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert "pytest" not in text, f"{script_rel} 不得在现场脚本中绑定 pytest"

    proc = subprocess.run(
        ["bash", str(path), "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_masked_chunk_l1_includes_action_dim_and_excludes_padding() -> None:
    pred = torch.zeros((1, 3, 7), dtype=torch.float32)
    target = torch.ones((1, 3, 7), dtype=torch.float32)
    mask = torch.tensor([[[1.0], [1.0], [0.0]]], dtype=torch.float32)
    total, count = masked_chunk_l1(pred, target, mask)
    assert total == pytest.approx(14.0)
    assert count == pytest.approx(14.0)


def test_resolve_checkpoints_dedupes_and_handles_steps(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    for step in (100, 200):
        ckpt = run_dir / "train_out" / "checkpoints" / f"{step:06d}" / "pretrained_model"
        ckpt.mkdir(parents=True)
        (ckpt / "config.json").write_text("{}", encoding="utf-8")

    resolved = resolve_checkpoints(run_dir, [100, 100, 200])
    assert [item["step"] for item in resolved] == [100, 200]


def test_synchronizer_rejects_future_and_missing_streams() -> None:
    sync = SampleSynchronizer()
    ts = 1_700_000_000.0
    cams = {
        "external": CameraFrame(np.zeros((16, 16, 3), dtype=np.uint8), ts),
        "wrist": CameraFrame(np.zeros((16, 16, 3), dtype=np.uint8), ts),
    }

    missing_action = RawArmFrame(
        state_joints=[0.0] * 6,
        state_gripper=0.0,
        action_joints=[0.0] * 6,
        action_gripper=0.0,
        state_joint_timestamp=ts,
        state_gripper_timestamp=ts,
        action_joint_timestamp=0.0,
        action_gripper_timestamp=ts,
        state_joint_hz=200.0,
        state_gripper_hz=200.0,
        action_joint_hz=0.0,
        action_gripper_hz=200.0,
    )
    with pytest.raises(RuntimeFailure, match="missing stream"):
        sync.build(missing_action, cams, ts)

    future_state = RawArmFrame(
        state_joints=[0.0] * 6,
        state_gripper=0.0,
        action_joints=[0.0] * 6,
        action_gripper=0.0,
        state_joint_timestamp=ts + 0.5,
        state_gripper_timestamp=ts,
        action_joint_timestamp=ts,
        action_gripper_timestamp=ts,
        state_joint_hz=200.0,
        state_gripper_hz=200.0,
        action_joint_hz=200.0,
        action_gripper_hz=200.0,
    )
    with pytest.raises(RuntimeFailure, match="future"):
        sync.build(future_state, cams, ts)


def test_validate_dataset_detects_nan_values(tmp_path: Path) -> None:
    root = tmp_path / "bad_ds"
    (root / "meta").mkdir(parents=True)
    (root / "data" / "chunk-000").mkdir(parents=True)
    (root / "meta" / "info.json").write_text(
        json.dumps({"total_episodes": 1, "total_frames": 1, "features": {}}),
        encoding="utf-8",
    )
    (root / "meta" / "piper_collection.json").write_text(
        json.dumps({"task": "t", "layout_id": "l"}),
        encoding="utf-8",
    )
    (root / "meta" / "piper_episodes.jsonl").write_text(
        json.dumps({"episode_index": 0, "task": "t", "layout_id": "l", "goal_region": "left"}) + "\n",
        encoding="utf-8",
    )
    table = pa.table(
        {
            STATE_KEY: [[float("nan"), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]],
            ACTION_KEY: [[0.0] * 7],
            "episode_index": [0],
            "frame_index": [0],
        }
    )
    pq.write_table(table, root / "data" / "chunk-000" / "file-000.parquet")

    report = validate_dataset(root)
    assert not report.ok
    assert any("NaN" in issue for issue in report.issues)
    assert isinstance(ValidationError("x"), Exception)


def test_setup_sh_dry_run_and_flag_validation() -> None:
    """setup.sh --dry-run must plan uv sync and reject unknown flags."""
    setup_sh = REPO_ROOT / "scripts" / "setup.sh"
    dry = subprocess.run(
        ["bash", str(setup_sh), "--dry-run", "--no-apt"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "--extra preview" not in dry.stdout
    assert "check env" in dry.stdout

    unknown = subprocess.run(
        ["bash", str(setup_sh), "--unknown-flag"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert unknown.returncode != 0


def test_activate_sh_does_not_enable_errexit_in_caller_shell() -> None:
    """Sourcing activate.sh must not leak set -euo pipefail into the user's shell."""
    activate_sh = REPO_ROOT / "scripts" / "activate.sh"
    res = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{activate_sh}" >/dev/null; false; echo "STILL_ALIVE:$?"',
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "STILL_ALIVE:1" in res.stdout
