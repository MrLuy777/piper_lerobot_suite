"""Pure-math safety guards, envelope clamping, step limits, and adaptive speed."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.specs import (
    ARM_DIM,
    ARM_DISPLAY_NAMES,
    GRIPPER_INDEX,
    mechanical_limits,
)

DEFAULT_JOINT_STEP_RAD = 0.05
DEFAULT_GRIPPER_STEP_M = 0.01
DEFAULT_ENVELOPE_MARGIN_RAD = 0.05
DEFAULT_ENVELOPE_MARGIN_M = 0.005


def envelope_from_stats(
    stats: dict,
    *,
    margin_rad: float = DEFAULT_ENVELOPE_MARGIN_RAD,
    margin_m: float = DEFAULT_ENVELOPE_MARGIN_M,
) -> list[tuple[float, float]]:
    """Compute a 7-DoF safety envelope from dataset ``stats.json`` action min/max."""
    action = stats.get("action") or {}
    lows, highs = action.get("min"), action.get("max")
    if not isinstance(lows, list) or not isinstance(highs, list):
        raise ValidationError("stats.json 缺少 action.min / action.max")
    if len(lows) != ARM_DIM or len(highs) != ARM_DIM:
        raise ValidationError(f"action 统计不是 {ARM_DIM} 维：min={len(lows)} max={len(highs)}")

    limits: list[tuple[float, float]] = []
    for index, (low, high) in enumerate(zip(lows, highs, strict=True)):
        margin = margin_m if index == GRIPPER_INDEX else margin_rad
        limits.append((float(low) - margin, float(high) + margin))
    return limits


def intersect_limits(
    envelope: Sequence[tuple[float, float]],
    mechanical: Sequence[tuple[float, float]] | None = None,
) -> list[tuple[float, float]]:
    """Intersect dataset envelope with mechanical physical limits."""
    mech = list(mechanical) if mechanical is not None else mechanical_limits()
    if len(envelope) != ARM_DIM or len(mech) != ARM_DIM:
        raise ValidationError(f"限位维度必须为 {ARM_DIM}")

    limits: list[tuple[float, float]] = []
    for index, ((env_lo, env_hi), (mech_lo, mech_hi)) in enumerate(
        zip(envelope, mech, strict=True)
    ):
        low = max(float(env_lo), float(mech_lo))
        high = min(float(env_hi), float(mech_hi))
        if low > high:
            name = ARM_DISPLAY_NAMES[index]
            raise ValidationError(
                f"{name} 的包络 [{env_lo:.3f}, {env_hi:.3f}] 与机械限位 "
                f"[{mech_lo:.3f}, {mech_hi:.3f}] 不相交"
            )
        limits.append((low, high))
    return limits


def clamp_limits(
    values: Sequence[float],
    limits: Sequence[tuple[float, float]],
) -> tuple[list[float], int]:
    """Clamp 7-DoF values into ``limits``; return ``(clamped, num_clamped_dims)``."""
    clamped: list[float] = []
    hits = 0
    for value, (low, high) in zip(values, limits, strict=True):
        number = float(value)
        if number < low:
            clamped.append(low)
            hits += 1
        elif number > high:
            clamped.append(high)
            hits += 1
        else:
            clamped.append(number)
    return clamped, hits


def limit_step(
    target: Sequence[float],
    base: Sequence[float],
    *,
    joint_step: float = DEFAULT_JOINT_STEP_RAD,
    gripper_step: float = DEFAULT_GRIPPER_STEP_M,
) -> tuple[list[float], int]:
    """Rate-limit single-step change relative to ``base`` command."""
    limited: list[float] = []
    hits = 0
    for index, (value, previous) in enumerate(zip(target, base, strict=True)):
        cap = gripper_step if index == GRIPPER_INDEX else joint_step
        delta = float(value) - float(previous)
        if delta > cap:
            limited.append(float(previous) + cap)
            hits += 1
        elif delta < -cap:
            limited.append(float(previous) - cap)
            hits += 1
        else:
            limited.append(float(value))
    return limited, hits


def adaptive_speed(
    step_rad: float,
    period: float,
    max_joint_spd: float = 3.0,
    gain: float = 1.0,
    low: int = 3,
    high: int = 100,
) -> int:
    """Compute firmware speed percentage so a step fills one control period."""
    if period <= 0 or max_joint_spd <= 0:
        return int(high)
    percent = float(step_rad) / (max_joint_spd * period) * 100.0 * gain
    return int(min(max(round(percent), int(low)), int(high)))


def effective_joint_step(
    command: Sequence[float],
    previous: Sequence[float],
    current_state: Sequence[float] | None = None,
    *,
    num_joints: int = 6,
) -> float:
    """Return max joint delta between cmd-step and current tracking gap for adaptive speed."""
    cmd_step = max(
        abs(float(a) - float(b))
        for a, b in zip(command[:num_joints], previous[:num_joints], strict=True)
    )
    if current_state is None:
        return cmd_step
    state_gap = max(
        abs(float(a) - float(s))
        for a, s in zip(command[:num_joints], current_state[:num_joints], strict=True)
    )
    return max(cmd_step, state_gap)


@dataclass
class GripperThrottle:
    """Deadband + minimum-interval state machine to avoid 0x159 gripper jitter."""

    deadband_m: float = 0.0005
    min_interval_s: float = 0.3
    max_step_m: float = DEFAULT_GRIPPER_STEP_M
    disabled: bool = False
    _last_sent_m: float | None = None
    _last_sent_at: float = 0.0

    def reset(self) -> None:
        self._last_sent_m = None
        self._last_sent_at = 0.0

    def next_command(self, target_m: float, now_s: float) -> float | None:
        """Return the gripper width (m) to send now, or ``None`` if throttled."""
        if self.disabled:
            return None
        target = max(float(target_m), 0.0)
        if self._last_sent_m is None:
            self._last_sent_m = target
            self._last_sent_at = float(now_s)
            return target

        delta = target - self._last_sent_m
        if abs(delta) < self.deadband_m:
            return None
        if float(now_s) - self._last_sent_at < self.min_interval_s:
            return None

        move = math.copysign(min(abs(delta), self.max_step_m), delta)
        sent = max(self._last_sent_m + move, 0.0)
        self._last_sent_m = sent
        self._last_sent_at = float(now_s)
        return sent


def action_statistics(rows: Sequence[Sequence[float]], band: dict | None = None) -> dict:
    """Summarize per-dimension action ranges and optional q01/q99 out-of-band counts."""
    array = np.asarray(rows, dtype=np.float64)
    if array.ndim != 2 or array.shape[1] != ARM_DIM:
        raise RuntimeFailure(f"动作统计需要 (steps, {ARM_DIM})，收到 {array.shape}")
    result: dict[str, object] = {
        "steps": int(array.shape[0]),
        "min": [round(float(value), 4) for value in array.min(axis=0)],
        "max": [round(float(value), 4) for value in array.max(axis=0)],
        "mean": [round(float(value), 4) for value in array.mean(axis=0)],
        "std": [round(float(value), 4) for value in array.std(axis=0)],
        "outside_q01_q99": None,
    }
    if band is not None:
        low = np.asarray(band["q01"], dtype=np.float64)
        high = np.asarray(band["q99"], dtype=np.float64)
        outside = ((array < low) | (array > high)).sum(axis=0)
        result["outside_q01_q99"] = [int(value) for value in outside]
    return result
