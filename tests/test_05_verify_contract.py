"""数据集校验契约：`inspect_dataset` 的判据。

对应 01_数据采集/04 校验与归档：piper-check 的退出码与 issues 是这一步的验收判据。
判定细节见 docs/01_数据采集/04_校验与归档.md 的「验收」。
"""

import shutil
import tempfile
from pathlib import Path

import numpy as np
import pytest

from piper_collect.check import inspect_dataset
from piper_collect.core import CameraFrame, RawArmFrame, SampleSynchronizer
from piper_collect.dataset import EpisodeWriter, build_features


def write_dataset(root: Path, frames: int = 2) -> Path:
    """写一个最小可读的数据集（image 模式，2 帧）。"""
    features = build_features(height=48, width=64, use_videos=False)
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    writer = EpisodeWriter.create(
        repo_id="local/piper_verify_contract",
        root=root,
        fps=10,
        features=features,
        use_videos=False,
    )
    sync = SampleSynchronizer()
    for index in range(frames):
        timestamp = 100.0 + index * 0.1
        arm = RawArmFrame(
            state_joints=[0] * 6,
            state_gripper=0,
            action_joints=[0] * 6,
            action_gripper=0,
            state_joint_timestamp=timestamp,
            state_gripper_timestamp=timestamp,
            action_joint_timestamp=timestamp,
            action_gripper_timestamp=timestamp,
            state_joint_hz=200.0,
            state_gripper_hz=200.0,
            action_joint_hz=200.0,
            action_gripper_hz=200.0,
        )
        sample = sync.build(
            arm,
            {
                "external": CameraFrame(image, timestamp),
                "wrist": CameraFrame(image.copy(), timestamp),
            },
            host_timestamp=timestamp + 0.01,
        )
        writer.add(sample, task="按示范搬运方块", episode_timestamp=index / 10)
    writer.save_episode()
    writer.finalize()
    return root


def test_healthy_dataset_has_no_issues() -> None:
    """刚写出的数据集必须 1 集 2 帧、issues 空；失败=落盘或校验契约坏了。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = write_dataset(Path(tmp) / "dataset")
        report = inspect_dataset(root)

    assert report["episodes"] == 1, f"应识别为 1 集，实际 {report['episodes']}"
    assert report["frames"] == 2, f"应有 2 帧，实际 {report['frames']}"
    assert report["issues"] == [], f"健康数据集不应有 issues：{report['issues']}"


def test_annotation_count_mismatch_is_reported() -> None:
    """注释行数与集数不一致必须报 issue；失败=校验会放过缺标注的数据集。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = write_dataset(Path(tmp) / "dataset")
        annotations = root / "meta" / "piper_episodes.jsonl"
        annotations.write_text('{"episode_index": 0}\n{"episode_index": 1}\n', encoding="utf-8")
        report = inspect_dataset(root)

    assert any("annotation count" in issue for issue in report["issues"]), (
        f"注释数 2 与集数 1 不一致时应报 issue，实际 {report['issues']}"
    )


def test_missing_parquet_is_reported() -> None:
    """没有 parquet 时必须明确报错，而不是返回空报告；失败=坏目录被当成有效数据集。"""
    with tempfile.TemporaryDirectory() as tmp:
        root = write_dataset(Path(tmp) / "dataset")
        shutil.rmtree(root / "data")
        report = inspect_dataset(root)

    assert report["episodes"] == 0
    assert "no parquet data files" in report["issues"]


if __name__ == "__main__":
    pytest.main([__file__])
