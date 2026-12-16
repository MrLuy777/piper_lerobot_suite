"""Model-agnostic LeRobot Policy loader and inference runner."""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
from lerobot.common.control_utils import predict_action
from lerobot.configs.policies import PreTrainedConfig
from lerobot.policies.factory import (
    get_policy_class,
    make_policy,
    make_pre_post_processors,
)
from lerobot.policies.pretrained import PreTrainedPolicy

from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.specs import ARM_DIM, IMAGE_KEYS, STATE_KEY


def resolve_device(name: str = "auto") -> torch.device:
    """Resolve ``auto`` / ``cpu`` / ``cuda`` into a ``torch.device``."""
    cleaned = name.strip().lower()
    if cleaned == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if cleaned in {"cpu", "cuda"}:
        if cleaned == "cuda" and not torch.cuda.is_available():
            raise ValidationError("请求了 device='cuda'，但当前环境 CUDA 不可用")
        return torch.device(cleaned)
    return torch.device(name)


@dataclass(frozen=True)
class PolicyPrediction:
    """Single-step policy inference output."""

    action: np.ndarray
    latency_ms: float
    refilled: bool


def _extract_rename_map(preprocessor: Any) -> dict[str, str]:
    """Extract ``rename_map`` from a loaded LeRobot preprocessor pipeline, if present."""
    for step in getattr(preprocessor, "steps", ()) or ():
        rmap = getattr(step, "rename_map", None)
        if isinstance(rmap, Mapping) and rmap:
            return {str(k): str(v) for k, v in rmap.items()}
    return {}


class PolicyRunner:
    """Unified wrapper around any LeRobot ``PreTrainedPolicy`` and processors."""

    def __init__(
        self,
        policy: PreTrainedPolicy,
        preprocessor: Any,
        postprocessor: Any,
        device: torch.device,
        *,
        use_amp: bool = False,
    ) -> None:
        self.policy = policy
        self.preprocessor = preprocessor
        self.postprocessor = postprocessor
        self.device = device
        self.use_amp = bool(use_amp)
        self._step_index = 0

    @classmethod
    def from_pretrained(
        cls,
        checkpoint: Path | str,
        *,
        device: str = "auto",
        n_action_steps: int | None = None,
        use_amp: bool | None = None,
        ds_meta: Any | None = None,
    ) -> PolicyRunner:
        """Load any LeRobot policy checkpoint using ``PreTrainedConfig`` + factory."""
        ckpt_path = Path(checkpoint)
        if not (ckpt_path / "config.json").is_file():
            raise ValidationError(f"不是有效的 checkpoint 目录（缺 config.json）：{ckpt_path}")

        torch_device = resolve_device(device)
        cfg = PreTrainedConfig.from_pretrained(str(ckpt_path))
        cfg.device = torch_device.type
        cfg.pretrained_path = ckpt_path

        chunk_size = getattr(cfg, "chunk_size", None)
        if n_action_steps is not None and hasattr(cfg, "n_action_steps"):
            steps = int(n_action_steps)
            if steps < 1:
                raise ValidationError(f"n_action_steps 必须是正整数，收到 {steps}")
            if chunk_size is not None and steps > int(chunk_size):
                steps = int(chunk_size)
            cfg.n_action_steps = steps

        overrides = {"device_processor": {"device": torch_device.type}}
        pre, post = make_pre_post_processors(
            cfg,
            pretrained_path=str(ckpt_path),
            preprocessor_overrides=overrides,
            postprocessor_overrides=overrides,
        )
        rename_map = _extract_rename_map(pre)

        has_defined_features = bool(getattr(cfg, "input_features", None)) and bool(
            getattr(cfg, "output_features", None)
        )
        if ds_meta is not None and not has_defined_features:
            policy = make_policy(cfg, ds_meta=ds_meta, rename_map=rename_map or None)
        else:
            policy_cls = get_policy_class(cfg.type)
            policy = policy_cls.from_pretrained(str(ckpt_path), config=cfg)
            policy.to(torch_device)

        policy.eval()
        policy.reset()
        amp_flag = bool(getattr(cfg, "use_amp", False)) if use_amp is None else bool(use_amp)
        return cls(policy, pre, post, torch_device, use_amp=amp_flag)

    @property
    def policy_type(self) -> str:
        return str(getattr(self.policy.config, "type", "unknown"))

    @property
    def chunk_size(self) -> int:
        return int(getattr(self.policy.config, "chunk_size", 1) or 1)

    @property
    def n_action_steps(self) -> int:
        return max(int(getattr(self.policy.config, "n_action_steps", 1) or 1), 1)

    @property
    def input_features(self) -> dict[str, Any]:
        return dict(getattr(self.policy.config, "input_features", {}) or {})

    @property
    def rename_map(self) -> dict[str, str]:
        return _extract_rename_map(self.preprocessor)

    @property
    def uses_language_task(self) -> bool:
        if self.policy_type == "smolvla":
            return True
        return any(
            hasattr(step, "tokenizer_name") or hasattr(step, "task_key")
            for step in getattr(self.preprocessor, "steps", ()) or ()
        )

    def validate_contract(
        self,
        expected_image_shapes: Mapping[str, tuple[int, int]] | None = None,
    ) -> list[str]:
        """Verify policy ``input_features`` matches the standard 3-way Piper contract."""
        features = self.input_features
        rmap = self.rename_map
        expected_keys = {STATE_KEY, *IMAGE_KEYS}
        mapped_expected = {rmap.get(k, k): k for k in expected_keys}
        problems: list[str] = []

        missing = sorted(
            f"{orig_key} (映射为 {policy_key})" if policy_key != orig_key else orig_key
            for policy_key, orig_key in mapped_expected.items()
            if policy_key not in features
        )
        allow_empty_cams = bool(rmap) or int(getattr(self.policy.config, "empty_cameras", 0) or 0) > 0
        extra = sorted(
            key
            for key in set(features) - set(mapped_expected)
            if not (allow_empty_cams and key.startswith("observation.images."))
        )
        if missing:
            problems.append(f"策略缺少标准输入特征：{', '.join(missing)}")
        if extra:
            problems.append(f"策略包含非标准输入特征（旧 8 路不兼容）：{', '.join(extra)}")

        state_policy_key = rmap.get(STATE_KEY, STATE_KEY)
        state_ft = features.get(state_policy_key)
        if state_ft is not None:
            state_shape = tuple(getattr(state_ft, "shape", None) or state_ft.get("shape", ()))
            max_state_dim = getattr(self.policy.config, "max_state_dim", None)
            if max_state_dim is not None:
                if len(state_shape) != 1 or state_shape[0] < 1 or state_shape[0] > int(max_state_dim):
                    problems.append(
                        f"{STATE_KEY} 维度 {state_shape} 超出 max_state_dim={max_state_dim} 范围"
                    )
            elif state_shape != (ARM_DIM,):
                problems.append(f"{STATE_KEY} 维度应为 ({ARM_DIM},)，当前为 {state_shape}")

        resizes_images = getattr(self.policy.config, "resize_imgs_with_padding", None) is not None
        if expected_image_shapes:
            for cam_name, (exp_h, exp_w) in expected_image_shapes.items():
                raw_key = cam_name if cam_name.startswith("observation.images.") else f"observation.images.{cam_name}"
                policy_key = rmap.get(raw_key, raw_key)
                ft = features.get(policy_key)
                if ft is None:
                    continue
                shape = tuple(getattr(ft, "shape", None) or ft.get("shape", ()))
                if resizes_images:
                    if len(shape) != 3 or 3 not in (shape[0], shape[2]):
                        problems.append(f"{raw_key} 形状 {shape} 不是有效 3 通道图像")
                elif shape not in {(3, exp_h, exp_w), (exp_h, exp_w, 3)}:
                    problems.append(f"{raw_key} 形状为 {shape}，与当前相机 {exp_h}x{exp_w} 不匹配")

        return problems

    def reset(self) -> None:
        """Reset policy internal action chunk state for a new episode."""
        self.policy.reset()
        self._step_index = 0

    def predict(
        self,
        observation: dict[str, np.ndarray],
        *,
        task: str = "",
    ) -> PolicyPrediction:
        """Run one control step of policy inference."""
        refilled = self._step_index % self.n_action_steps == 0
        started = time.perf_counter()
        tensor = predict_action(
            observation,
            self.policy,
            self.device,
            self.preprocessor,
            self.postprocessor,
            self.use_amp,
            task=task,
        )
        latency_ms = (time.perf_counter() - started) * 1000.0
        action = np.asarray(tensor.detach().cpu().numpy(), dtype=np.float64).ravel()
        if action.shape[0] < ARM_DIM:
            raise RuntimeFailure(f"策略输出维度不足 {ARM_DIM}：{action.shape}")
        self._step_index += 1
        return PolicyPrediction(action=action[:ARM_DIM], latency_ms=latency_ms, refilled=refilled)
