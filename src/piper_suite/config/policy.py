"""Lightweight LeRobot policy checkpoint contract inspector (pure JSON, no torch)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from piper_suite.errors import UsageError, ValidationError
from piper_suite.specs import ACTION_KEY, ARM_DIM, IMAGE_KEYS, STATE_KEY


def _extract_feature_shape(feature: Any) -> tuple[int, ...]:
    raw_shape = getattr(feature, "shape", None)
    if raw_shape is None and isinstance(feature, Mapping):
        raw_shape = feature.get("shape", ())
    if raw_shape is None:
        return ()
    return tuple(int(dim) for dim in raw_shape)


def _extract_feature_type(feature: Any) -> str:
    raw_type = getattr(feature, "type", None)
    if raw_type is None and isinstance(feature, Mapping):
        raw_type = feature.get("type", "")
    if hasattr(raw_type, "value"):
        return str(raw_type.value)
    return str(raw_type or "")


def _format_features(features: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    formatted: dict[str, dict[str, Any]] = {}
    for key in sorted(features):
        feat = features[key]
        entry: dict[str, Any] = {"shape": list(_extract_feature_shape(feat))}
        feat_type = _extract_feature_type(feat)
        if feat_type:
            entry["type"] = feat_type
        formatted[str(key)] = entry
    return formatted


def extract_rename_map_from_dir(checkpoint_dir: Path) -> dict[str, str]:
    """Read observation ``rename_map`` from ``policy_preprocessor.json`` if present."""
    pre_path = checkpoint_dir / "policy_preprocessor.json"
    if not pre_path.is_file():
        return {}
    try:
        raw = json.loads(pre_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"无法解析 {pre_path}：{exc}") from exc

    merged: dict[str, str] = {}
    for step in raw.get("steps") or []:
        if not isinstance(step, Mapping):
            continue
        cfg = step.get("config")
        if not isinstance(cfg, Mapping):
            continue
        rmap = cfg.get("rename_map")
        if isinstance(rmap, Mapping):
            for src, dst in rmap.items():
                merged[str(src)] = str(dst)
    return merged


def resolve_checkpoint_dir(checkpoint: Path | str) -> Path:
    """Resolve a checkpoint directory containing ``config.json``."""
    raw_path = Path(checkpoint).expanduser()
    if (raw_path / "config.json").is_file():
        return raw_path.resolve()
    pretrained = raw_path / "pretrained_model"
    if (pretrained / "config.json").is_file():
        return pretrained.resolve()
    raise UsageError(f"不是有效的 checkpoint 目录（缺 config.json）：{raw_path}")


def validate_policy_contract(
    input_features: Mapping[str, Any],
    *,
    output_features: Mapping[str, Any] | None = None,
    rename_map: Mapping[str, str] | None = None,
    empty_cameras: int = 0,
    max_state_dim: int | None = None,
    max_action_dim: int | None = None,
    resizes_images: bool = False,
    expected_image_shapes: Mapping[str, tuple[int, int]] | None = None,
) -> list[str]:
    """Verify policy features match the standard 3-way Piper contract."""
    rmap = dict(rename_map or {})
    expected_keys = {STATE_KEY, *IMAGE_KEYS}
    mapped_expected = {rmap.get(k, k): k for k in expected_keys}
    problems: list[str] = []

    missing = sorted(
        f"{orig_key} (映射为 {policy_key})" if policy_key != orig_key else orig_key
        for policy_key, orig_key in mapped_expected.items()
        if policy_key not in input_features
    )
    allow_empty_cams = bool(rmap) or int(empty_cameras or 0) > 0
    extra = sorted(
        key
        for key in set(input_features) - set(mapped_expected)
        if not (allow_empty_cams and str(key).startswith("observation.images."))
    )
    if missing:
        problems.append(f"策略缺少标准输入特征：{', '.join(missing)}")
    if extra:
        problems.append(f"策略包含非标准输入特征（旧 8 路不兼容）：{', '.join(extra)}")

    state_policy_key = rmap.get(STATE_KEY, STATE_KEY)
    state_ft = input_features.get(state_policy_key)
    if state_ft is not None:
        state_shape = _extract_feature_shape(state_ft)
        if max_state_dim is not None:
            if len(state_shape) != 1 or state_shape[0] < 1 or state_shape[0] > int(max_state_dim):
                problems.append(
                    f"{STATE_KEY} 维度 {state_shape} 超出 max_state_dim={max_state_dim} 范围"
                )
        elif state_shape != (ARM_DIM,):
            problems.append(f"{STATE_KEY} 维度应为 ({ARM_DIM},)，当前为 {state_shape}")

    if expected_image_shapes:
        for cam_name, (exp_h, exp_w) in expected_image_shapes.items():
            raw_key = cam_name if cam_name.startswith("observation.images.") else f"observation.images.{cam_name}"
            policy_key = rmap.get(raw_key, raw_key)
            ft = input_features.get(policy_key)
            if ft is None:
                continue
            shape = _extract_feature_shape(ft)
            if resizes_images:
                if len(shape) != 3 or 3 not in (shape[0], shape[2]):
                    problems.append(f"{raw_key} 形状 {shape} 不是有效 3 通道图像")
            elif shape not in {(3, exp_h, exp_w), (exp_h, exp_w, 3)}:
                problems.append(f"{raw_key} 形状为 {shape}，与当前相机 {exp_h}x{exp_w} 不匹配")

    if output_features is not None:
        action_ft = output_features.get(ACTION_KEY)
        if action_ft is None:
            problems.append(f"策略缺少标准输出特征：{ACTION_KEY}")
        else:
            action_shape = _extract_feature_shape(action_ft)
            if max_action_dim is not None:
                if len(action_shape) != 1 or action_shape[0] < ARM_DIM or action_shape[0] > int(max_action_dim):
                    problems.append(
                        f"{ACTION_KEY} 维度 {action_shape} 超出 [{ARM_DIM}, {max_action_dim}] 范围"
                    )
            elif action_shape != (ARM_DIM,):
                problems.append(f"{ACTION_KEY} 维度应为 ({ARM_DIM},)，当前为 {action_shape}")

    return problems


def check_policy_checkpoint(
    checkpoint: Path | str,
    *,
    expected_image_shapes: Mapping[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Inspect a checkpoint's ``config.json`` and validate the 3-way Piper contract."""
    ckpt_dir = resolve_checkpoint_dir(checkpoint)
    cfg_path = ckpt_dir / "config.json"
    try:
        raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"无法解析 {cfg_path}：{exc}") from exc
    if not isinstance(raw_cfg, Mapping):
        raise ValidationError(f"{cfg_path} 内容必须是 JSON 对象")

    input_features = raw_cfg.get("input_features")
    output_features = raw_cfg.get("output_features")
    if not isinstance(input_features, Mapping):
        input_features = {}
    if not isinstance(output_features, Mapping):
        output_features = {}

    rename_map = extract_rename_map_from_dir(ckpt_dir)
    max_state_dim = raw_cfg.get("max_state_dim")
    max_action_dim = raw_cfg.get("max_action_dim")
    issues = validate_policy_contract(
        input_features,
        output_features=output_features,
        rename_map=rename_map,
        empty_cameras=int(raw_cfg.get("empty_cameras") or 0),
        max_state_dim=int(max_state_dim) if max_state_dim is not None else None,
        max_action_dim=int(max_action_dim) if max_action_dim is not None else None,
        resizes_images=raw_cfg.get("resize_imgs_with_padding") is not None,
        expected_image_shapes=expected_image_shapes,
    )

    return {
        "ok": not issues,
        "checkpoint": str(ckpt_dir),
        "policy_type": str(raw_cfg.get("type") or "unknown"),
        "chunk_size": raw_cfg.get("chunk_size"),
        "n_action_steps": raw_cfg.get("n_action_steps"),
        "rename_map": rename_map,
        "input_features": _format_features(input_features),
        "output_features": _format_features(output_features),
        "expected_cameras": {
            cam: [height, width] for cam, (height, width) in (expected_image_shapes or {}).items()
        },
        "issues": issues,
    }
