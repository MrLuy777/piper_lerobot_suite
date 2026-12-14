"""Offline unit tests for piper_suite.data (collect, validate, merge, split)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from lerobot.datasets.lerobot_dataset import LeRobotDataset

from piper_suite.data.collect import (
    EpisodeWriter,
    SampleSynchronizer,
    append_episode_annotation,
    capture_frames,
    probe_snapshot,
    promote_dataset,
    write_collection_spec,
)
from piper_suite.data.merge import merge_datasets
from piper_suite.data.split import compute_split
from piper_suite.data.validate import validate_dataset
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.camera import CameraFrame
from piper_suite.hardware.can import RawArmFrame
from piper_suite.specs import STANDARD_FEATURE_KEYS


def _sample_arm(host_ts: float, *, state_age: float = 0.01) -> RawArmFrame:
    return RawArmFrame(
        state_joints=[0.0, 10_000.0, -20_000.0, 0.0, 5_000.0, 0.0],
        state_gripper=40_000.0,
        action_joints=[1_000.0, 11_000.0, -19_000.0, 0.0, 6_000.0, 0.0],
        action_gripper=42_000.0,
        state_joint_timestamp=host_ts - state_age,
        state_gripper_timestamp=host_ts - state_age,
        action_joint_timestamp=host_ts - 0.02,
        action_gripper_timestamp=host_ts - 0.02,
        state_joint_hz=200.0,
        state_gripper_hz=200.0,
        action_joint_hz=180.0,
        action_gripper_hz=180.0,
    )


def _sample_cameras(host_ts: float, *, skew: float = 0.01, shape=(64, 64)) -> dict[str, CameraFrame]:
    h, w = shape
    return {
        "external": CameraFrame(image=np.full((h, w, 3), 120, dtype=np.uint8), timestamp=host_ts - 0.01),
        "wrist": CameraFrame(image=np.full((h, w, 3), 80, dtype=np.uint8), timestamp=host_ts - 0.01 - skew),
    }


def _create_dataset(
    root: Path,
    *,
    repo_id: str,
    task: str,
    layout_id: str,
    goals: list[str],
    fps: int = 10,
) -> Path:
    sync = SampleSynchronizer()
    writer = EpisodeWriter.create(
        repo_id=repo_id,
        root=root,
        fps=fps,
        external_shape=(64, 64),
        wrist_shape=(64, 64),
        use_videos=False,
    )
    write_collection_spec(
        root,
        {
            "root": str(root),
            "repo_id": repo_id,
            "task": task,
            "layout_id": layout_id,
            "episodes": len(goals),
            "goal_sequence": goals,
            "fps": fps,
        },
    )
    t0 = 1_700_000_000.0
    for ep_idx, goal in enumerate(goals):
        for frame_idx in range(3):
            ts = t0 + ep_idx * 10.0 + frame_idx * 0.1
            sample = sync.build(_sample_arm(ts), _sample_cameras(ts), host_timestamp=ts)
            writer.add(sample, task=task)
        writer.save_episode()
        append_episode_annotation(
            root,
            ep_idx,
            goal_region=goal,
            layout_id=layout_id,
            task=task,
        )
    writer.finalize()
    return root


def test_collect_writes_only_standard_3_way_features_and_separates_quality(tmp_path: Path) -> None:
    root = _create_dataset(
        tmp_path / "batch1",
        repo_id="local/batch1",
        task="pickcube",
        layout_id="layout-A",
        goals=["left", "center"],
    )

    reloaded = LeRobotDataset(repo_id="local/batch1", root=root)
    assert set(reloaded.features) >= STANDARD_FEATURE_KEYS
    for legacy_key in (
        "observation.state_raw",
        "action_raw",
        "observation.stream_age_s",
        "observation.camera_age_s",
        "observation.stream_hz",
        "observation.host_time_s",
    ):
        assert legacy_key not in reloaded.features

    quality = json.loads((root / "meta" / "piper_quality.json").read_text(encoding="utf-8"))
    assert quality["total_episodes"] == 2
    assert quality["total_frames"] == 6
    assert quality["max_state_age_s"] <= 0.2
    assert quality["min_state_hz"] >= 180.0

    report = validate_dataset(root, expect_episodes=2)
    assert report.ok, report.issues


def test_probe_snapshot_and_capture_frames_contract(tmp_path: Path) -> None:
    ts = 1_700_000_000.0
    ok_snap = probe_snapshot(_sample_arm(ts), _sample_cameras(ts), ts)
    assert ok_snap["valid"] is True
    assert ok_snap["error"] is None

    bad_snap = probe_snapshot(_sample_arm(ts, state_age=0.5), _sample_cameras(ts), ts)
    assert bad_snap["valid"] is False
    assert "stale" in str(bad_snap["error"])

    sync = SampleSynchronizer()
    with pytest.raises(RuntimeFailure, match="偏斜"):
        sync.build(_sample_arm(ts), _sample_cameras(ts, skew=0.2), ts)

    writer = EpisodeWriter.create(
        "local/paced",
        tmp_path / "paced",
        fps=10,
        external_shape=(64, 64),
        use_videos=False,
    )
    capture_frames(
        writer,
        lambda: sync.build(_sample_arm(ts), _sample_cameras(ts), ts),
        task="pickcube",
        frame_count=2,
        fps=10,
        sleep=lambda _: None,
    )
    writer.save_episode()
    writer.finalize()
    assert (tmp_path / "paced" / "meta" / "piper_quality.json").is_file()


def test_validate_requires_mandatory_annotations_p3_2(tmp_path: Path) -> None:
    root = _create_dataset(
        tmp_path / "ds",
        repo_id="local/ds",
        task="pickcube",
        layout_id="layout-A",
        goals=["left"],
    )
    (root / "meta" / "piper_episodes.jsonl").unlink()
    report = validate_dataset(root)
    assert not report.ok
    assert any("piper_episodes.jsonl" in issue for issue in report.issues)


def test_merge_and_stratified_split_and_promote(tmp_path: Path) -> None:
    staging = tmp_path / "captures"
    archive = tmp_path / "archive"
    staging.mkdir()
    archive.mkdir()

    b1 = _create_dataset(
        staging / "20261214_1000_pickcube_A",
        repo_id="local/b1",
        task="pickcube",
        layout_id="layout-A",
        goals=["left", "center"],
    )
    b2 = _create_dataset(
        staging / "20261214_1010_pickcube_B",
        repo_id="local/b2",
        task="pickcube",
        layout_id="layout-B",
        goals=["right"],
    )

    promoted_b1 = promote_dataset(b1, archive, expect_episodes=2)
    promoted_b2 = promote_dataset(b2, archive, expect_episodes=1)
    assert promoted_b1.is_dir() and not b1.exists()
    assert promoted_b2.is_dir()

    merged_root = archive / "pickcube" / "merged_all"
    result = merge_datasets([promoted_b1, promoted_b2], merged_root)
    assert result["total_episodes"] == 3
    assert result["total_frames"] == 9
    assert validate_dataset(merged_root, expect_episodes=3).ok

    split_layout = compute_split(merged_root, holdout_layout_ids=["layout-B"])
    assert split_layout.holdout_episodes == (2,)
    assert split_layout.train_episodes == (0, 1)

    split_region = compute_split(merged_root, holdout_goal_regions=["left"])
    assert split_region.holdout_episodes == (0,)
    assert split_region.train_episodes == (1, 2)

    with pytest.raises(ValidationError, match="未匹配"):
        compute_split(merged_root, holdout_layout_ids=["layout-Z"])
