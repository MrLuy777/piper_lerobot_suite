"""Machine hardware profile loader and validator."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from piper_suite.errors import UsageError, ValidationError
from piper_suite.specs import CAMERA_NAMES


@dataclass(frozen=True)
class CameraConfig:
    """Independent configuration for a single V4L2/OpenCV camera."""

    path: str
    width: int
    height: int
    fps: int
    fourcc: str | None = None
    buffer_size: int = 1


@dataclass(frozen=True)
class MachineConfig:
    """Local hardware and storage profile for a workstation."""

    can_interface: str
    external_camera: CameraConfig
    wrist_camera: CameraConfig
    data_dir: Path
    captures_dir: Path
    default_fps: int = 10
    default_episodes: int = 3
    default_episode_seconds: float = 20.0

    @property
    def cameras(self) -> dict[str, CameraConfig]:
        return {"external": self.external_camera, "wrist": self.wrist_camera}


def _require_nonempty_str(value: object, label: str, errors: list[str]) -> str:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{label} 必须是非空字符串，当前为 {value!r}")
        return ""
    return value.strip()


def _require_positive_int(value: object, label: str, errors: list[str]) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        errors.append(f"{label} 必须是正整数，当前为 {value!r}")
        return -1
    return value


def _require_positive_number(value: object, label: str, errors: list[str]) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or float(value) <= 0
    ):
        errors.append(f"{label} 必须是正数，当前为 {value!r}")
        return -1.0
    return float(value)


def _parse_camera(
    raw: object,
    name: str,
    *,
    check_devices: bool,
    errors: list[str],
) -> CameraConfig | None:
    if not isinstance(raw, dict):
        errors.append(f"缺少 [cameras.{name}] 段")
        return None

    missing = [key for key in ("path", "width", "height", "fps") if key not in raw]
    if missing:
        errors.append(f"[cameras.{name}] 缺少必填字段：{', '.join(missing)}")
        return None

    path = _require_nonempty_str(raw["path"], f"[cameras.{name}].path", errors)
    width = _require_positive_int(raw["width"], f"[cameras.{name}].width", errors)
    height = _require_positive_int(raw["height"], f"[cameras.{name}].height", errors)
    fps = _require_positive_int(raw["fps"], f"[cameras.{name}].fps", errors)

    fourcc_raw = raw.get("fourcc")
    fourcc: str | None = None
    if fourcc_raw is not None:
        fourcc_str = _require_nonempty_str(fourcc_raw, f"[cameras.{name}].fourcc", errors)
        if fourcc_str and (len(fourcc_str) != 4 or not fourcc_str.isascii()):
            errors.append(
                f"[cameras.{name}].fourcc 必须是 4 位 ASCII 字符（如 MJPG），当前为 {fourcc_str!r}"
            )
        elif fourcc_str:
            fourcc = fourcc_str.upper()

    buffer_size = _require_positive_int(
        raw.get("buffer_size", 1),
        f"[cameras.{name}].buffer_size",
        errors,
    )

    if check_devices and path and not Path(path).exists():
        errors.append(f"[cameras.{name}].path 指向的设备节点不存在：{path}")

    return CameraConfig(
        path=path,
        width=width,
        height=height,
        fps=fps,
        fourcc=fourcc,
        buffer_size=buffer_size,
    )


def _resolve_dir(raw: object, label: str, base_dir: Path, errors: list[str]) -> Path:
    text = _require_nonempty_str(raw, label, errors)
    if not text:
        return base_dir
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return path


def load_machine_config(
    path: Path | str,
    *,
    check_devices: bool = False,
    base_dir: Path | None = None,
) -> MachineConfig:
    """Load and validate a ``machine.toml`` hardware profile."""
    config_path = Path(path)
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"无法读取硬件配置文件 {config_path}：{exc}") from exc

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise UsageError(f"TOML 语法错误（{config_path}）：{exc}") from exc

    if base_dir is None:
        resolved = config_path.resolve()
        base_dir = resolved.parent.parent if resolved.parent.name == "configs" else resolved.parent

    errors: list[str] = []

    can_block = data.get("can")
    if not isinstance(can_block, dict):
        errors.append("缺少 [can] 段")
        can_interface = ""
    else:
        can_interface = _require_nonempty_str(can_block.get("interface"), "[can].interface", errors)

    cameras_block = data.get("cameras")
    parsed_cameras: dict[str, CameraConfig | None] = {}
    if not isinstance(cameras_block, dict):
        errors.append("缺少 [cameras] 段")
        for name in CAMERA_NAMES:
            parsed_cameras[name] = None
    else:
        for name in CAMERA_NAMES:
            parsed_cameras[name] = _parse_camera(
                cameras_block.get(name),
                name,
                check_devices=check_devices,
                errors=errors,
            )

    if (
        parsed_cameras.get("external") is not None
        and parsed_cameras.get("wrist") is not None
        and parsed_cameras["external"].path
        and parsed_cameras["external"].path == parsed_cameras["wrist"].path
    ):
        errors.append(
            f"[cameras.external].path 与 [cameras.wrist].path 不能相同：{parsed_cameras['external'].path}"
        )

    storage_block = data.get("storage")
    if not isinstance(storage_block, dict):
        errors.append("缺少 [storage] 段")
        data_dir = base_dir
        captures_dir = base_dir
    else:
        data_dir = _resolve_dir(storage_block.get("data_dir"), "[storage].data_dir", base_dir, errors)
        captures_dir = _resolve_dir(
            storage_block.get("captures_dir"),
            "[storage].captures_dir",
            base_dir,
            errors,
        )

    collection_block = data.get("collection") or {}
    if not isinstance(collection_block, dict):
        errors.append("[collection] 必须是映射段")
        default_fps, default_episodes, default_episode_seconds = 10, 3, 20.0
    else:
        default_fps = _require_positive_int(
            collection_block.get("default_fps", 10),
            "[collection].default_fps",
            errors,
        )
        default_episodes = _require_positive_int(
            collection_block.get("default_episodes", 3),
            "[collection].default_episodes",
            errors,
        )
        default_episode_seconds = _require_positive_number(
            collection_block.get("default_episode_seconds", 20.0),
            "[collection].default_episode_seconds",
            errors,
        )

    if errors:
        detail = "\n".join(f"- {item}" for item in errors)
        raise ValidationError(f"硬件配置校验失败（{config_path}）：\n{detail}")

    assert parsed_cameras["external"] is not None
    assert parsed_cameras["wrist"] is not None
    return MachineConfig(
        can_interface=can_interface,
        external_camera=parsed_cameras["external"],
        wrist_camera=parsed_cameras["wrist"],
        data_dir=data_dir,
        captures_dir=captures_dir,
        default_fps=default_fps,
        default_episodes=default_episodes,
        default_episode_seconds=default_episode_seconds,
    )
