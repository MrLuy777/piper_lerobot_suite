"""配置层用例：`configs/*.example` 与 `configs/tasks.yaml` 的 schema。

对应 00_环境配置/03_硬件信息：配置写错时在这里失败，而不是等到 probe 才炸。
底层判定见 docs/00_环境配置/03_硬件信息.md 的「验收」。
"""

import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CAMERAS = ROOT / "configs" / "cameras.example.toml"
LOCAL_ENV = ROOT / "configs" / "local.env.example"
TASKS = ROOT / "configs" / "tasks.yaml"

ALLOWED_REGIONS = {"left", "center", "right"}


def load_cameras() -> dict:
    return tomllib.loads(CAMERAS.read_text(encoding="utf-8"))


def test_cameras_example_has_required_sections_and_fields() -> None:
    """两段两相机、四个字段齐全；失败=示例配置被改坏，复制后必然填不起来。"""
    config = load_cameras()
    for section in ("external", "wrist"):
        assert section in config, f"cameras.example.toml 缺少 [{section}] 段"
        block = config[section]
        for key in ("path", "width", "height", "fps"):
            assert key in block, f"[{section}] 缺少字段 {key}"
        assert isinstance(block["path"], str) and block["path"].strip(), (
            f"[{section}].path 必须是非空字符串，实际 {block['path']!r}"
        )
        for key in ("width", "height", "fps"):
            value = block[key]
            assert isinstance(value, int) and not isinstance(value, bool) and value > 0, (
                f"[{section}].{key} 必须是正整数，实际 {value!r}"
            )


def test_cameras_example_sections_share_capture_params() -> None:
    """两路相机的 width/height/fps 必须一致；失败=采集器只有一组取图参数。"""
    config = load_cameras()
    external, wrist = config["external"], config["wrist"]
    for key in ("width", "height", "fps"):
        assert external[key] == wrist[key], (
            f"external 与 wrist 的 {key} 不一致（{external[key]} != {wrist[key]}），"
            "采集器只有一组 --width/--height/--camera-fps"
        )


def test_local_env_example_declares_required_keys() -> None:
    """local.env.example 必须声明关键键，且 PIPER_FPS 可解析为正整数。"""
    values: dict[str, str] = {}
    for line in LOCAL_ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")

    for key in ("PIPER_CAN", "PIPER_DATA_DIR", "PIPER_FPS", "PIPER_CAPTURES_DIR"):
        assert key in values, f"local.env.example 缺少 {key}"

    fps = values["PIPER_FPS"]
    assert fps.isdigit() and int(fps) > 0, f"PIPER_FPS 必须是正整数，实际 {fps!r}"


def test_tasks_yaml_tasks_are_valid() -> None:
    """每个任务都要有 description / episode_seconds / regions，region 只能是 left/center/right。"""
    data = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "tasks.yaml 顶层必须是映射"
    tasks = data.get("tasks")
    assert isinstance(tasks, dict) and tasks, "tasks.yaml 缺少非空的 tasks: 段"

    for name, spec in tasks.items():
        assert isinstance(spec, dict), f"tasks.{name} 必须是映射"
        description = spec.get("description")
        assert isinstance(description, str) and description.strip(), (
            f"tasks.{name}.description 必须是非空字符串"
        )
        seconds = spec.get("episode_seconds")
        assert isinstance(seconds, (int, float)) and seconds > 0, (
            f"tasks.{name}.episode_seconds 必须是正数，实际 {seconds!r}"
        )
        regions = spec.get("regions")
        assert isinstance(regions, list) and regions, f"tasks.{name}.regions 必须是非空列表"
        for region in regions:
            assert isinstance(region, str) and region.strip(), (
                f"tasks.{name}.regions 只能包含非空字符串"
            )
            assert "," not in region, f"tasks.{name}.regions 的项不能包含逗号：{region!r}"
            assert region in ALLOWED_REGIONS, (
                f"tasks.{name}.regions 只接受 left/center/right，实际 {region!r}"
            )


if __name__ == "__main__":
    pytest.main([__file__])
