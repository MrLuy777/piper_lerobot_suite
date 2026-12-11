"""配置层用例：`configs/*.example` 的 schema。

对应 00_环境配置/03_硬件信息：配置写错时在这里失败，而不是等到 probe 才炸。
底层判定见 docs/00_环境配置/03_硬件信息.md 的「验收」。
"""

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CAMERAS = ROOT / "configs" / "cameras.example.toml"
LOCAL_ENV = ROOT / "configs" / "local.env.example"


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
    """local.env.example 必须一行一键声明全部键；FPS/集数可解析为正整数，区域在允许集合内。"""
    values: dict[str, str] = {}
    for line in LOCAL_ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        # 行内注释形如 `KEY=value  # 说明`，取值时按 shell 的规则截掉。
        value = value.split("#", 1)[0].strip().strip('"').strip("'")
        values[key.strip()] = value

    for key in (
        "PIPER_CAN",
        "PIPER_DATA_DIR",
        "PIPER_FPS",
        "PIPER_CAPTURES_DIR",
        "PIPER_TASK",
        "PIPER_GOAL_REGION",
        "PIPER_LAYOUT_ID",
        "PIPER_EPISODES",
        "PIPER_EPISODE_SECONDS",
    ):
        assert key in values, f"local.env.example 缺少 {key}"

    fps = values["PIPER_FPS"]
    assert fps.isdigit() and int(fps) > 0, f"PIPER_FPS 必须是正整数，实际 {fps!r}"

    episodes = values["PIPER_EPISODES"]
    assert episodes.isdigit() and int(episodes) > 0, (
        f"PIPER_EPISODES 必须是正整数，实际 {episodes!r}"
    )

    region = values["PIPER_GOAL_REGION"]
    assert region in {"left", "center", "right"}, (
        f"PIPER_GOAL_REGION 只接受 left/center/right，实际 {region!r}"
    )

    layout = values["PIPER_LAYOUT_ID"]
    assert layout and "," not in layout, f"PIPER_LAYOUT_ID 必须是非空且不含逗号，实际 {layout!r}"


if __name__ == "__main__":
    pytest.main([__file__])
