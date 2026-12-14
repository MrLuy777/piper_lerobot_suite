"""Physical constants, unit conversions, and standard 3-feature LeRobot schema."""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

ARM_DIM = 7
NUM_JOINTS = 6
GRIPPER_INDEX = 6

ARM_NAMES: tuple[str, ...] = (
    "joint_1",
    "joint_2",
    "joint_3",
    "joint_4",
    "joint_5",
    "joint_6",
    "gripper",
)
ARM_DISPLAY_NAMES: tuple[str, ...] = ("j1", "j2", "j3", "j4", "j5", "j6", "夹爪")

# Piper 6-joint mechanical limits in degrees and gripper stroke limit in millimetres.
JOINT_LIMITS_DEG: tuple[tuple[float, float], ...] = (
    (-150.0, 150.0),
    (0.0, 180.0),
    (-170.0, 0.0),
    (-100.0, 100.0),
    (-70.0, 70.0),
    (-120.0, 120.0),
)
GRIPPER_LIMIT_MM = 68.0
GRIPPER_LIMIT_M = GRIPPER_LIMIT_MM / 1000.0

# Standard 3-way policy/dataset feature contract (ADR-03: no telemetry in observations).
STATE_KEY = "observation.state"
ACTION_KEY = "action"
IMAGE_EXTERNAL_KEY = "observation.images.external"
IMAGE_WRIST_KEY = "observation.images.wrist"
IMAGE_KEYS: tuple[str, ...] = (IMAGE_EXTERNAL_KEY, IMAGE_WRIST_KEY)
CAMERA_NAMES: tuple[str, ...] = ("external", "wrist")
STANDARD_FEATURE_KEYS: frozenset[str] = frozenset({STATE_KEY, ACTION_KEY, *IMAGE_KEYS})
FAILURE_MODES: tuple[str, ...] = ("不动", "抖动", "抓空", "越界", "中途停", "未完成")
VALID_GOAL_REGIONS: frozenset[str] = frozenset({"left", "center", "right"})


def joint_limits_rad() -> tuple[tuple[float, float], ...]:
    """Return the 6 joint mechanical limits converted to radians."""
    return tuple((math.radians(low), math.radians(high)) for low, high in JOINT_LIMITS_DEG)


def mechanical_limits() -> list[tuple[float, float]]:
    """Return 7-DoF mechanical limits in SI units (rad for joints, m for gripper)."""
    return [*joint_limits_rad(), (0.0, GRIPPER_LIMIT_M)]


def raw_arm_to_si(
    joints_millidegrees: Sequence[float],
    gripper_micrometres: float,
) -> np.ndarray:
    """Convert 6 Piper joints (millidegrees) and gripper stroke (micrometres) to SI."""
    if len(joints_millidegrees) != NUM_JOINTS:
        raise ValueError(f"expected {NUM_JOINTS} joints, got {len(joints_millidegrees)}")
    joints_radians = np.deg2rad(np.asarray(joints_millidegrees, dtype=np.float64) / 1_000.0)
    return np.asarray([*joints_radians, float(gripper_micrometres) / 1_000_000.0], dtype=np.float32)


def si_to_raw_joints(joints_rad: Sequence[float]) -> tuple[int, ...]:
    """Convert 6 joint angles in radians to Piper SDK millidegrees."""
    if len(joints_rad) != NUM_JOINTS:
        raise ValueError(f"expected {NUM_JOINTS} joints, got {len(joints_rad)}")
    return tuple(round(math.degrees(float(rad)) * 1_000.0) for rad in joints_rad)


def si_to_raw_gripper(gripper_m: float) -> int:
    """Convert gripper opening in metres to Piper SDK micrometres."""
    return round(float(gripper_m) * 1_000_000.0)


def build_dataset_features(
    external_shape: tuple[int, int],
    wrist_shape: tuple[int, int] | None = None,
    *,
    use_videos: bool = True,
) -> dict[str, dict]:
    """Build the standard 3-way LeRobot dataset feature dictionary.

    Args:
        external_shape: ``(height, width)`` of the external camera.
        wrist_shape: ``(height, width)`` of the wrist camera; defaults to ``external_shape``.
        use_videos: Whether image streams use ``video`` or ``image`` dtype.
    """
    ext_h, ext_w = external_shape
    wri_h, wri_w = wrist_shape if wrist_shape is not None else external_shape
    image_dtype = "video" if use_videos else "image"
    names = list(ARM_NAMES)
    return {
        STATE_KEY: {"dtype": "float32", "shape": (ARM_DIM,), "names": names},
        ACTION_KEY: {"dtype": "float32", "shape": (ARM_DIM,), "names": names},
        IMAGE_EXTERNAL_KEY: {
            "dtype": image_dtype,
            "shape": (ext_h, ext_w, 3),
            "names": ["height", "width", "channel"],
        },
        IMAGE_WRIST_KEY: {
            "dtype": image_dtype,
            "shape": (wri_h, wri_w, 3),
            "names": ["height", "width", "channel"],
        },
    }
