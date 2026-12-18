"""Shared CLI helpers for machine profile resolution, confirmation, and printing."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from piper_suite.config.machine import CameraConfig, MachineConfig, load_machine_config
from piper_suite.errors import UsageError, ValidationError


def default_machine_path() -> Path | None:
    """Locate ``configs/machine.toml`` from cwd first, then upward from package root."""
    cwd_candidate = Path("configs/machine.toml")
    if cwd_candidate.is_file():
        return cwd_candidate
    for parent in Path(__file__).resolve().parents:
        repo_candidate = parent / "configs" / "machine.toml"
        if repo_candidate.is_file():
            return repo_candidate
    return None


def resolve_machine_config(
    machine_arg: str | Path | None,
    *,
    can_override: str | None = None,
    ext_camera_override: str | None = None,
    wri_camera_override: str | None = None,
    width_override: int | None = None,
    height_override: int | None = None,
    camera_fps_override: int | None = None,
    captures_dir_override: str | Path | None = None,
    data_dir_override: str | Path | None = None,
    require_config: bool = False,
) -> MachineConfig:
    """Load ``machine.toml`` if present/provided, then apply explicit CLI overrides."""
    path = Path(machine_arg).expanduser() if machine_arg else default_machine_path()
    if path is not None:
        base = load_machine_config(path, check_devices=False)
    elif require_config:
        raise UsageError(
            "未找到本机硬件配置 configs/machine.toml；请先从 configs/machine.example.toml 复制配置，或显式传 --machine <路径>"
        )
    else:
        base = MachineConfig(
            can_interface="can0",
            external_camera=CameraConfig("/dev/video0", 640, 480, 30, fourcc="MJPG", buffer_size=1),
            wrist_camera=CameraConfig("/dev/video2", 640, 480, 30, fourcc="MJPG", buffer_size=1),
            data_dir=Path("../50_datasets").resolve(),
            captures_dir=Path("captures").resolve(),
        )

    ext = CameraConfig(
        path=ext_camera_override or base.external_camera.path,
        width=width_override or base.external_camera.width,
        height=height_override or base.external_camera.height,
        fps=camera_fps_override or base.external_camera.fps,
        fourcc=base.external_camera.fourcc,
        buffer_size=base.external_camera.buffer_size,
    )
    wri = CameraConfig(
        path=wri_camera_override or base.wrist_camera.path,
        width=width_override or base.wrist_camera.width,
        height=height_override or base.wrist_camera.height,
        fps=camera_fps_override or base.wrist_camera.fps,
        fourcc=base.wrist_camera.fourcc,
        buffer_size=base.wrist_camera.buffer_size,
    )
    return MachineConfig(
        can_interface=can_override or base.can_interface,
        external_camera=ext,
        wrist_camera=wri,
        data_dir=Path(data_dir_override).expanduser().resolve() if data_dir_override else base.data_dir,
        captures_dir=Path(captures_dir_override).expanduser().resolve() if captures_dir_override else base.captures_dir,
    )


def add_machine_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--machine", default=None, help="本机硬件配置文件（默认 configs/machine.toml）")
    parser.add_argument("--can", default=None, help="覆盖 CAN 接口名（如 can0）")
    parser.add_argument("--external-camera", default=None, help="覆盖外置相机设备节点")
    parser.add_argument("--wrist-camera", default=None, help="覆盖腕部相机设备节点")
    parser.add_argument("--width", type=int, default=None, help="覆盖相机宽")
    parser.add_argument("--height", type=int, default=None, help="覆盖相机高")
    parser.add_argument("--camera-fps", type=int, default=None, help="覆盖相机帧率")


def confirm_word(word: str, *, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        raise ValidationError(f"非交互终端下需要 --yes 以跳过 {word} 确认")
    try:
        answer = input(f"输入 {word} 继续，其它取消：")
    except EOFError:
        return False
    return answer.strip().upper() == word
