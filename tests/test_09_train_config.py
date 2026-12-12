"""train_config.py 的行为契约：holdout 校验、训练集补集、render 注入 dataset.episodes。"""

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TRAIN_CONFIG = ROOT / "scripts" / "lib" / "train_config.py"


def make_dataset(tmp_path: Path, episodes: int = 4) -> Path:
    root = tmp_path / "ds"
    (root / "meta").mkdir(parents=True, exist_ok=True)
    (root / "meta" / "info.json").write_text(
        json.dumps(
            {
                "total_episodes": episodes,
                "total_frames": episodes * 10,
                "codebase_version": "v3.0",
            }
        ),
        encoding="utf-8",
    )
    return root


def make_config(tmp_path: Path, root: Path, holdout: str, steps: str = "100") -> Path:
    """holdout 与 steps 都用字符串，方便写出空值/非法值。"""
    steps_line = "" if steps == "" else f"  steps: {steps}\n"
    cfg = tmp_path / "act.yaml"
    cfg.write_text(
        f"""_run:
  dataset_root: {root}
  task_name: T
  output_parent: {tmp_path / "runs"}
{steps_line}  batch_size: 2
  holdout_episodes: {holdout}
policy:
  type: act
dataset:
  use_imagenet_stats: false
""",
        encoding="utf-8",
    )
    return cfg


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TRAIN_CONFIG), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def parse_output(stdout: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in stdout.splitlines():
        key, _, value = line.partition("=")
        values[key] = value
    return values


def test_holdout_is_complemented_into_train_list(tmp_path: Path) -> None:
    """holdout [1, 3] 必须得到训练集 [0, 2]；失败=补集算错"""
    root = make_dataset(tmp_path, episodes=4)
    cfg = make_config(tmp_path, root, "[1, 3]")
    result = run("run", str(cfg))
    assert result.returncode == 0, result.stderr
    values = parse_output(result.stdout)
    assert values["RUN_HOLDOUT_EPISODES"] == "1,3"
    assert values["RUN_TRAIN_EPISODES"] == "0,2"
    assert values["RUN_TRAIN_COUNT"] == "2"
    assert values["RUN_EPISODES"] == "4"


def test_empty_holdout_trains_everything(tmp_path: Path) -> None:
    """holdout 为空时不排除任何集；失败=空列表被当成非法"""
    root = make_dataset(tmp_path, episodes=3)
    cfg = make_config(tmp_path, root, "[]")
    result = run("run", str(cfg))
    assert result.returncode == 0, result.stderr
    values = parse_output(result.stdout)
    assert values["RUN_HOLDOUT_EPISODES"] == ""
    assert values["RUN_TRAIN_EPISODES"] == "0,1,2"
    assert values["RUN_TRAIN_COUNT"] == "3"


def test_holdout_out_of_range_exits_3(tmp_path: Path) -> None:
    """越界索引必须退出 3；失败=越界被放过，训练时才炸"""
    root = make_dataset(tmp_path, episodes=4)
    cfg = make_config(tmp_path, root, "[0, 9]")
    result = run("run", str(cfg))
    assert result.returncode == 3
    assert "越界" in result.stderr


def test_holdout_covering_everything_exits_3(tmp_path: Path) -> None:
    """留出全部集必须退出 3；失败=训练集为空仍被接受"""
    root = make_dataset(tmp_path, episodes=3)
    cfg = make_config(tmp_path, root, "[0, 1, 2]")
    result = run("run", str(cfg))
    assert result.returncode == 3
    assert "训练集为空" in result.stderr


def test_duplicate_holdout_exits_3(tmp_path: Path) -> None:
    """重复索引必须退出 3；失败=去重静默吞掉手误"""
    root = make_dataset(tmp_path, episodes=4)
    cfg = make_config(tmp_path, root, "[1, 1]")
    result = run("run", str(cfg))
    assert result.returncode == 3
    assert "重复" in result.stderr


def test_steps_follow_train_count(tmp_path: Path) -> None:
    """steps 留空时按训练集数 × 300 推导；失败=分母用了总集数"""
    root = make_dataset(tmp_path, episodes=4)
    cfg = make_config(tmp_path, root, "[1]", steps="")
    result = run("run", str(cfg))
    assert result.returncode == 0, result.stderr
    assert parse_output(result.stdout)["RUN_STEPS"] == str(3 * 300)


def test_render_injects_episode_list_and_strips_run(tmp_path: Path) -> None:
    """render 必须写 dataset.episodes 且剥掉 _run；失败=把 holdout 交给 lerobot 或漏传 episodes"""
    root = make_dataset(tmp_path, episodes=4)
    cfg = make_config(tmp_path, root, "[1, 3]")
    out = tmp_path / "resolved.yaml"
    result = run("render", str(cfg), str(out), str(tmp_path / "out"))
    assert result.returncode == 0, result.stderr
    rendered = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert "_run" not in rendered
    assert rendered["dataset"]["root"] == str(root)
    assert rendered["dataset"]["episodes"] == [0, 2]
    assert rendered["dataset"]["use_imagenet_stats"] is False
