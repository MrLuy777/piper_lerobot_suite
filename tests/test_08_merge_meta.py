"""合并元数据契约：注解偏移、spec 重建、schema 拒绝。

对应 01_数据采集/04 校验与归档：合并脚本必须保住 goal_region / layout_id，
并按源顺序把 episode_index 重排成连续区间。
判定细节见 docs/命令参考/run-merge.md。
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "lib" / "merge_dataset.py"
_SPEC = importlib.util.spec_from_file_location("merge_dataset", _MODULE_PATH)
merge_dataset = importlib.util.module_from_spec(_SPEC)
sys.modules["merge_dataset"] = merge_dataset  # dataclass 需要能按 __module__ 找到模块
_SPEC.loader.exec_module(merge_dataset)


def make_source(
    tmp_path: Path,
    name: str,
    *,
    task: str = "pick",
    layout: str = "A",
    episodes: int = 2,
    fps: int = 10,
    frames: int = 20,
) -> merge_dataset.Source:
    """写最小元数据（没有 parquet）；只测合并器的纯元数据逻辑。"""
    root = tmp_path / name
    meta = root / "meta"
    meta.mkdir(parents=True)
    features = {
        "observation.state": {"dtype": "float32", "shape": [7]},
        "action": {"dtype": "float32", "shape": [7]},
    }
    info = {
        "codebase_version": "v3.0",
        "fps": fps,
        "robot_type": "piper",
        "total_episodes": episodes,
        "total_frames": frames,
        "features": features,
    }
    spec = {
        "task": task,
        "layout_id": layout,
        "episodes": episodes,
        "fps": fps,
        "state": {"order": ["joint_1"], "units": ["rad"]},
        "action": {"order": ["joint_1"], "units": ["rad"]},
    }
    (meta / "info.json").write_text(json.dumps(info), encoding="utf-8")
    (meta / "piper_collection.json").write_text(json.dumps(spec), encoding="utf-8")
    with (meta / "piper_episodes.jsonl").open("w", encoding="utf-8") as stream:
        for index in range(episodes):
            stream.write(
                json.dumps(
                    {
                        "episode_index": index,
                        "goal_region": "center",
                        "layout_id": layout,
                        "task": task,
                        "success": True,
                    }
                )
                + "\n"
            )
    return merge_dataset._load_source(root)


def test_episode_indexes_are_offset_and_labels_kept(tmp_path: Path) -> None:
    """Green 0..1 + Yellow 0..1 → 0..3，layout/goal 原样保留。失败=训练集索引错位或标注串源。"""
    green = make_source(tmp_path, "green", layout="Green")
    yellow = make_source(tmp_path, "yellow", layout="Yellow")
    rows = merge_dataset._build_annotations([green, yellow])

    assert [row["episode_index"] for row in rows] == [0, 1, 2, 3]
    assert [row["layout_id"] for row in rows] == ["Green", "Green", "Yellow", "Yellow"]
    assert [row["goal_region"] for row in rows] == ["center"] * 4
    assert rows[2]["source_root"] == str(yellow.root.resolve())
    assert rows[2]["source_episode_index"] == 0


def test_spec_marks_mixed_layout_and_task(tmp_path: Path) -> None:
    """同 task 不同 layout → layout=mixed；task 不同 → task=mixed。失败=合并集被误标成单一布局。"""
    green = make_source(tmp_path, "green", layout="Green")
    yellow = make_source(tmp_path, "yellow", layout="Yellow")
    rows = merge_dataset._build_annotations([green, yellow])
    spec = merge_dataset._build_spec([green, yellow], tmp_path / "out", "local/out", rows)

    assert spec["task"] == "pick"
    assert spec["layout_id"] == "mixed"
    assert spec["episodes"] == 4
    assert spec["goal_sequence"] == ["center"] * 4
    assert spec["merged"] is True
    assert len(spec["source_roots"]) == 2

    other = make_source(tmp_path, "other", task="place", layout="B")
    rows = merge_dataset._build_annotations([green, other])
    spec = merge_dataset._build_spec([green, other], tmp_path / "out2", "local/out2", rows)
    assert spec["task"] == "mixed"
    assert spec["layout_id"] == "mixed"


def test_schema_mismatch_names_source_and_field(tmp_path: Path) -> None:
    """fps/features 不一致必须拒绝，并指出是源 2 的哪个字段。失败=坏数据被静默拼进训练集。"""
    first = make_source(tmp_path, "first")
    second = make_source(tmp_path, "second", fps=15)
    with pytest.raises(merge_dataset.InvalidInput, match=r"源 2.*fps.*15.*10"):
        merge_dataset._check_compatible([first, second])


def test_annotation_gap_is_rejected(tmp_path: Path) -> None:
    """注解索引缺号必须拒绝。失败=合并后 episode_index 与 info.json 对不上。"""
    source = make_source(tmp_path, "gap", episodes=2)
    path = source.root / "meta" / "piper_episodes.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text(lines[0] + "\n", encoding="utf-8")

    with pytest.raises(merge_dataset.InvalidInput, match=r"episode_index.*不一致"):
        merge_dataset._load_source(source.root)


def test_output_cannot_live_inside_source(tmp_path: Path) -> None:
    """输出落在源根里必须拒绝。失败=合并会往只读的源数据里写。"""
    first = make_source(tmp_path, "first")
    second = make_source(tmp_path, "second")
    with pytest.raises(merge_dataset.InvalidInput, match=r"输出不能放在源根里面"):
        merge_dataset._check_output(first.root / "merged", [first, second])
