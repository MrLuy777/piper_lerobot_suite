"""eval_offline.py 的配置契约：mode 守卫、checkpoint 解析、与 manifest 的冲突校验。"""

import json
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "lib"))

from eval_offline import (
    ConfigError,
    check_against_manifest,
    load_config,
    resolve_checkpoints,
    resolve_run,
)


def make_dataset(base: Path, name: str = "ds", episodes: int = 4) -> Path:
    root = base / name
    (root / "meta").mkdir(parents=True, exist_ok=True)
    (root / "meta" / "info.json").write_text(
        json.dumps({"total_episodes": episodes, "total_frames": episodes * 10, "fps": 30}),
        encoding="utf-8",
    )
    return root


def make_run(tmp_path: Path, root: Path, steps=(400, 800), train_episodes=(0, 1, 2)) -> Path:
    run = tmp_path / "run"
    ckpt_root = run / "train_out" / "checkpoints"
    for step in steps:
        pretrained = ckpt_root / f"{step:06d}" / "pretrained_model"
        pretrained.mkdir(parents=True, exist_ok=True)
        (pretrained / "config.json").write_text("{}", encoding="utf-8")
    (ckpt_root / "last").symlink_to(f"{steps[-1]:06d}")
    (run / "train_manifest.json").write_text(
        json.dumps({"dataset_root": str(root), "dataset": {"train_episodes": list(train_episodes)}}),
        encoding="utf-8",
    )
    return run


def write_config(tmp_path: Path, root: Path, run: Path | None = None, **overrides) -> Path:
    config = {
        "mode": "eval",
        "run": str(run) if run else str(tmp_path / "run"),
        "checkpoint": "latest",
        "dataset_root": str(root),
        "episodes": [3],
        "train_episodes": [],
        "allow_train_episodes": False,
        "output_parent": str(tmp_path / "captures"),
    }
    config.update(overrides)
    path = tmp_path / "eval.yaml"
    path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    return path


def test_valid_config_parses(tmp_path: Path) -> None:
    """合法配置解析出 eval 模式与排序去重后的 episodes；失败=解析口径漂移"""
    root = make_dataset(tmp_path)
    config, meta = load_config(write_config(tmp_path, root, episodes=[3, 3, 1]))
    assert config["mode"] == "eval"
    assert config["episodes"] == [1, 3]
    assert meta["episodes"] == 4


def test_mode_must_be_eval(tmp_path: Path) -> None:
    """训练配置误传给评估脚本必须报错；失败=mode 守卫失效"""
    root = make_dataset(tmp_path)
    with pytest.raises(ConfigError, match="mode"):
        load_config(write_config(tmp_path, root, mode="train+eval"))


def test_unknown_field_is_rejected(tmp_path: Path) -> None:
    """评估配置里的未知字段必须报错；失败=手滑写错键被静默忽略"""
    root = make_dataset(tmp_path)
    with pytest.raises(ConfigError, match="未知字段"):
        load_config(write_config(tmp_path, root, episodes_typo=[1]))


def test_episodes_out_of_range_is_rejected(tmp_path: Path) -> None:
    """越界 episode 必须报错；失败=评估到不存在的数据上"""
    root = make_dataset(tmp_path, episodes=4)
    with pytest.raises(ConfigError, match="越界"):
        load_config(write_config(tmp_path, root, episodes=[4]))


def test_empty_episodes_is_rejected(tmp_path: Path) -> None:
    """评估集为空必须报错；失败=空评估产出好看的空指标"""
    root = make_dataset(tmp_path)
    with pytest.raises(ConfigError, match="非空"):
        load_config(write_config(tmp_path, root, episodes=[]))


def test_latest_resolves_symlink_to_real_step(tmp_path: Path) -> None:
    """latest 必须解到真实 step 目录；失败=软链一动溯源就断"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root)
    config, _ = load_config(write_config(tmp_path, root, run=run))
    checkpoints = resolve_checkpoints(resolve_run(config, None), config["checkpoint"])
    assert len(checkpoints) == 1
    assert checkpoints[0]["label"] == "latest"
    assert checkpoints[0]["step"] == 800
    assert checkpoints[0]["path"].endswith("000800/pretrained_model")


def test_all_lists_every_step_sorted(tmp_path: Path) -> None:
    """all 必须按步数升序列出全部 checkpoint；失败=漏评或乱序"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root, steps=(1600, 400, 800))
    config, _ = load_config(write_config(tmp_path, root, run=run, checkpoint="all"))
    checkpoints = resolve_checkpoints(resolve_run(config, None), "all")
    assert [item["step"] for item in checkpoints] == [400, 800, 1600]


def test_overlap_with_train_episodes_is_rejected(tmp_path: Path) -> None:
    """评估集碰到训练集必须报错；失败=拿训练集当泛化结果"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root, train_episodes=(0, 1, 2))
    config, _ = load_config(write_config(tmp_path, root, run=run, episodes=[1]))
    with pytest.raises(ConfigError, match="重叠"):
        check_against_manifest(resolve_run(config, None), config, allow_train=False)


def test_overlap_is_recorded_when_allowed(tmp_path: Path) -> None:
    """显式放行后必须留痕 leakage=true；失败=泄漏结果无法识别"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root, train_episodes=(0, 1, 2))
    config, _ = load_config(write_config(tmp_path, root, run=run, episodes=[1]))
    result = check_against_manifest(resolve_run(config, None), config, allow_train=True)
    assert result["checked"] is True
    assert result["leakage"] is True
    assert result["overlap"] == [1]


def test_missing_manifest_is_unchecked(tmp_path: Path) -> None:
    """没有 manifest 时只警告、不拦；失败=换台机器就评不了"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root)
    (run / "train_manifest.json").unlink()
    config, _ = load_config(write_config(tmp_path, root, run=run, episodes=[3]))
    result = check_against_manifest(resolve_run(config, None), config, allow_train=False)
    assert result["checked"] is False
    assert result["leakage"] is False


def test_different_dataset_is_not_blocked(tmp_path: Path) -> None:
    """跨布局评测只记录、不拦；失败=泛化评测被误杀"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root)
    other = make_dataset(tmp_path, name="other", episodes=4)
    config, _ = load_config(
        write_config(tmp_path, root, run=run, dataset_root=str(other), episodes=[3])
    )
    result = check_against_manifest(resolve_run(config, None), config, allow_train=False)
    assert result["checked"] is True
    assert result["leakage"] is False


def test_train_episodes_rest_is_complement(tmp_path: Path) -> None:
    """rest 必须是全集减去 episodes；失败=训练组算错"""
    root = make_dataset(tmp_path, episodes=4)
    config, _ = load_config(write_config(tmp_path, root, episodes=[3], train_episodes="rest"))
    assert config["train_episodes"] == [0, 1, 2]


def test_empty_train_episodes_is_off(tmp_path: Path) -> None:
    """[] 表示关闭附加组；失败=空列表被当成配置错误"""
    root = make_dataset(tmp_path)
    config, _ = load_config(write_config(tmp_path, root, episodes=[3], train_episodes=[]))
    assert config["train_episodes"] is None


def test_train_episodes_overlapping_main_group_is_rejected(tmp_path: Path) -> None:
    """附加组与主组重叠必须报错；失败=同一集被算两遍"""
    root = make_dataset(tmp_path, episodes=4)
    with pytest.raises(ConfigError, match="重复"):
        load_config(write_config(tmp_path, root, episodes=[3], train_episodes=[3, 0]))


def test_checkpoint_list_resolves_in_order(tmp_path: Path) -> None:
    """checkpoint 列表按给定顺序展开；失败=多选退化成单选或乱序"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root, steps=(400, 800, 1600))
    config, _ = load_config(write_config(tmp_path, root, run=run, checkpoint=[1600, 400]))
    checkpoints = resolve_checkpoints(resolve_run(config, None), config["checkpoint"])
    assert [item["step"] for item in checkpoints] == [1600, 400]


def test_checkpoint_list_rejects_latest(tmp_path: Path) -> None:
    """latest/all 是展开语义，不能混进列表；失败=列表里出现不确定项"""
    root = make_dataset(tmp_path)
    with pytest.raises(ConfigError, match="latest"):
        load_config(write_config(tmp_path, root, checkpoint=[400, "latest"]))


def test_checkpoint_list_dedupes(tmp_path: Path) -> None:
    """重复步数去重，保持首次出现顺序；失败=同一 checkpoint 被评两遍"""
    root = make_dataset(tmp_path)
    run = make_run(tmp_path, root, steps=(400, 800))
    config, _ = load_config(write_config(tmp_path, root, run=run, checkpoint=[800, 400, 800]))
    checkpoints = resolve_checkpoints(resolve_run(config, None), config["checkpoint"])
    assert [item["step"] for item in checkpoints] == [800, 400]
