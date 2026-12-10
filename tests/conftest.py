"""pytest 公共辅助：仓库路径、本地硬件配置、CLI 入口。

`hardware` marker 已在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 中注册，
这里不重复注册，只提供：

- ``repo_root()``：仓库根目录
- ``load_cameras_config()``：读 ``configs/cameras.toml``，缺失时 skip
- ``capture_settings()``：把 ``[external]/[wrist]`` 归一成 probe/record 参数
- ``load_local_env()``：读 ``configs/local.env``，缺失时 skip
- ``piper_collect_command()`` / ``piper_check_command()``：优先用已安装的
  console script，否则回退到 ``python -m ...``，保证 ``uv run pytest`` 与
  裸解释器（已安装本包）下都能工作。

``configs/cameras.toml`` 的格式与 ``configs/cameras.example.toml`` 一致：
``[external]`` / ``[wrist]`` 两段，各含 ``path``、``width``、``height``、``fps``
（``fps`` 是相机取图帧率，数据集采样率取 ``local.env`` 的 ``PIPER_FPS``）。
"""

from __future__ import annotations

import shutil
import sys
import tomllib
from pathlib import Path

import pytest


def repo_root() -> Path:
    """返回仓库根目录（``tests/`` 的上一级）。"""
    return Path(__file__).resolve().parents[1]


def load_cameras_config() -> dict:
    """读取 ``configs/cameras.toml``；文件不存在时跳过当前测试。"""
    path = repo_root() / "configs" / "cameras.toml"
    if not path.is_file():
        pytest.skip(f"缺少相机配置 {path}（可从 configs/cameras.example.toml 复制）")
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    missing = [name for name in ("external", "wrist") if name not in config]
    if missing:
        pytest.fail(f"{path} 缺少段落: {', '.join(missing)}（对照 cameras.example.toml）")
    return config


def capture_settings(config: dict) -> dict:
    """把 ``[external]/[wrist]`` 归一成采集子进程需要的参数。"""
    try:
        external = config["external"]
        wrist = config["wrist"]
        settings = {
            "external": str(external["path"]),
            "wrist": str(wrist["path"]),
            "width": int(external["width"]),
            "height": int(external["height"]),
            "camera_fps": int(external["fps"]),
        }
    except (KeyError, TypeError, ValueError) as error:
        pytest.fail(f"configs/cameras.toml 字段不完整或类型不对: {error!r}")

    for key in ("width", "height", "fps"):
        if external[key] != wrist[key]:
            pytest.fail(
                f"external 与 wrist 的 {key} 不一致，采集器只接受一组取图参数"
            )
    return settings


def load_local_env() -> dict[str, str]:
    """读取 ``configs/local.env`` 的 KEY=VALUE；文件不存在时跳过当前测试。"""
    path = repo_root() / "configs" / "local.env"
    if not path.is_file():
        pytest.skip(f"缺少本地环境文件 {path}（可从 configs/local.env.example 复制）")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def piper_collect_command() -> list[str]:
    """返回调用 ``piper-collect`` 的命令前缀。"""
    executable = shutil.which("piper-collect")
    if executable:
        return [executable]
    return [sys.executable, "-m", "piper_collect"]


def piper_check_command() -> list[str]:
    """返回调用 ``piper-check`` 的命令前缀。"""
    executable = shutil.which("piper-check")
    if executable:
        return [executable]
    return [sys.executable, "-m", "piper_collect.check"]
