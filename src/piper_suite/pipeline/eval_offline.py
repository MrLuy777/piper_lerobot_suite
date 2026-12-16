"""Model-agnostic offline evaluation with dataset caching and diagnostic metrics."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import numpy as np

from piper_suite.adapter.policy import PolicyRunner
from piper_suite.config.experiment import EvalExperimentConfig, load_eval_experiment
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.specs import ARM_DIM, ARM_NAMES

CHECKPOINT_RE = re.compile(r"^\d+$")


def resolve_run_dir(config: EvalExperimentConfig, override: str | Path | None = None) -> Path:
    run = Path(override).expanduser() if override else config.run
    if not (run / "train_out" / "checkpoints").is_dir():
        raise ValidationError(f"run 下没有 train_out/checkpoints：{run}")
    return run


def resolve_checkpoints(run: Path, spec: str | int | list[int | str]) -> list[dict[str, Any]]:
    """Resolve ``latest`` / ``all`` / step / path / list into concrete checkpoint paths."""
    items = spec if isinstance(spec, list) else [spec]
    out: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for item in items:
        for resolved in _resolve_one(run, str(item).strip()):
            if resolved["path"] not in seen_paths:
                seen_paths.add(resolved["path"])
                out.append(resolved)
    return out


def _resolve_one(run: Path, spec: str) -> list[dict[str, Any]]:
    ckpt_root = run / "train_out" / "checkpoints"

    def describe(path: Path, label: str) -> dict[str, Any]:
        pretrained = path / "pretrained_model"
        if not pretrained.is_dir():
            if (path / "config.json").is_file():
                pretrained = path
            else:
                raise ValidationError(f"checkpoint 缺少 pretrained_model 或 config.json：{path}")
        name = path.name
        return {
            "label": label,
            "step": int(name) if name.isdigit() else None,
            "path": str(pretrained.resolve()),
        }

    if spec == "latest":
        last = ckpt_root / "last"
        if not last.exists():
            raise ValidationError(f"缺少 last 指针：{last}")
        return [describe(Path(last).resolve(), "latest")]

    if spec == "all":
        steps = sorted(
            (d for d in ckpt_root.iterdir() if d.is_dir() and d.name.isdigit()),
            key=lambda d: int(d.name),
        )
        if not steps:
            raise ValidationError(f"没有可评估的 checkpoint：{ckpt_root}")
        return [describe(d, d.name) for d in steps]

    if CHECKPOINT_RE.match(spec):
        candidate = ckpt_root / f"{int(spec):06d}"
        if not candidate.is_dir():
            raise ValidationError(f"checkpoint 不存在：{candidate}")
        return [describe(candidate, spec)]

    path = Path(spec).expanduser()
    if not path.is_absolute():
        raise ValidationError(f"checkpoint 须写绝对路径，或用 latest/all/步数：{spec}")
    if not path.exists():
        raise ValidationError(f"checkpoint 不存在：{path}")
    return [describe(path, path.name)]


def check_against_manifest(
    run: Path,
    eval_episodes: tuple[int, ...],
    allow_train: bool,
) -> dict[str, Any]:
    """Ensure evaluation episodes do not silently leak training episodes."""
    manifest_path = run / "train_manifest.json"
    result: dict[str, Any] = {"checked": False, "overlap": [], "leakage": False}
    if not manifest_path.is_file():
        return result
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return result

    train_episodes = (manifest.get("dataset") or {}).get("train_episodes")
    if not isinstance(train_episodes, list):
        return result

    result["checked"] = True
    overlap = sorted(set(eval_episodes) & set(train_episodes))
    result["overlap"] = overlap
    if overlap and not allow_train:
        raise ValidationError(
            f"评估集与训练集重叠 {overlap}；确认要评估训练集请设置 allow_train=True"
        )
    result["leakage"] = bool(overlap)
    return result


def masked_chunk_l1(pred, target, mask) -> tuple[float, float]:
    """Element-wise masked L1 sum and valid element count (including action_dim)."""
    diff = (pred - target).abs()
    return float((diff * mask).sum()), float(mask.sum() * diff.shape[-1])


def _dataset_cache_key(
    cfg: Any,
    episodes: tuple[int, ...],
    delta_timestamps: dict | None,
    rename_map: dict[str, str] | None = None,
) -> tuple:
    frozen_delta = tuple(
        (k, tuple(float(t) for t in v))
        for k, v in sorted((delta_timestamps or {}).items())
    )
    frozen_rename = tuple(sorted((rename_map or {}).items()))
    return (tuple(episodes), frozen_delta, tuple(sorted((cfg.input_features or {}).keys())), frozen_rename)


def _evaluate_group(
    runner: PolicyRunner,
    dataset: Any,
    episodes: tuple[int, ...],
    batch_size: int,
    *,
    check_roundtrip: bool,
) -> dict[str, Any]:
    import torch
    from lerobot.utils.constants import ACTION

    cfg = runner.policy.config
    reverse_rename = {policy_key: ds_key for ds_key, policy_key in runner.rename_map.items()}
    ds_features = set(getattr(dataset, "features", {}) or {})
    input_keys: list[str] = []
    for feat_key in cfg.input_features:
        ds_key = reverse_rename.get(feat_key, feat_key)
        if (not ds_features or ds_key in ds_features) and ds_key not in input_keys:
            input_keys.append(ds_key)
    tensor_keys = [*input_keys, ACTION, "action_is_pad"]
    n_action_steps = runner.n_action_steps

    ep_col = [int(item) for item in dataset.hf_dataset["episode_index"]]
    fr_col = [int(item) for item in dataset.hf_dataset["frame_index"]]
    by_episode: dict[int, list[int]] = {}
    for idx, frame in enumerate(fr_col):
        ep = ep_col[idx]
        if ep in episodes and frame % n_action_steps == 0:
            by_episode.setdefault(ep, []).append(idx)
    if not by_episode:
        raise RuntimeFailure("评估集里没有重规划点")

    episode_losses: list[float] = []
    dim_sum = np.zeros(ARM_DIM, dtype=np.float64)
    dim_count = 0.0
    step_sum: np.ndarray | None = None
    step_count: np.ndarray | None = None
    smoothness_vals: list[float] = []

    with torch.inference_mode():
        for pos, ep in enumerate(sorted(by_episode)):
            indices = by_episode[ep]
            ep_total = 0.0
            ep_count = 0.0
            for start in range(0, len(indices), batch_size):
                items = [dataset[i] for i in indices[start : start + batch_size]]
                raw: dict[str, Any] = {key: torch.stack([item[key] for item in items]) for key in tensor_keys}
                if items and "task" in items[0]:
                    raw["task"] = [str(item["task"]) for item in items]
                processed = runner.preprocessor(raw)

                if check_roundtrip and pos == 0 and start == 0:
                    roundtrip = float(
                        (runner.postprocessor(processed[ACTION]).cpu() - raw[ACTION]).abs().max()
                    )
                    if roundtrip > 1e-4:
                        raise RuntimeFailure(
                            f"归一化往返误差 {roundtrip:.2e}，processor 与 checkpoint 不匹配"
                        )

                pred = runner.policy.predict_action_chunk(processed)
                target = processed[ACTION]
                mask_2d = (~processed["action_is_pad"]).float()  # (B, T)
                mask_3d = mask_2d.unsqueeze(-1)  # (B, T, 1)

                batch_total, batch_count = masked_chunk_l1(pred, target, mask_3d)
                ep_total += batch_total
                ep_count += batch_count

                diff_abs = (pred - target).abs() * mask_3d  # (B, T, D)
                dim_sum += diff_abs.sum(dim=(0, 1)).detach().cpu().numpy()
                dim_count += float(mask_2d.sum())

                # Per-timestep L1 curve across chunk horizon T
                horizon = int(diff_abs.shape[1])
                if step_sum is None or step_count is None:
                    step_sum = np.zeros(horizon, dtype=np.float64)
                    step_count = np.zeros(horizon, dtype=np.float64)
                step_sum += diff_abs.sum(dim=(0, 2)).detach().cpu().numpy()
                step_count += mask_2d.sum(dim=0).detach().cpu().numpy() * diff_abs.shape[-1]

                # Action smoothness: mean |pred[:, t+1] - pred[:, t]| over valid adjacent steps
                if horizon >= 2:
                    pair_mask = mask_2d[:, 1:] * mask_2d[:, :-1]  # (B, T-1)
                    pair_valid = float(pair_mask.sum()) * diff_abs.shape[-1]
                    if pair_valid > 0:
                        tv = ((pred[:, 1:] - pred[:, :-1]).abs() * pair_mask.unsqueeze(-1)).sum()
                        smoothness_vals.append(float(tv) / pair_valid)

            if ep_count == 0:
                raise RuntimeFailure(f"episode {ep} 没有有效样本")
            episode_losses.append(ep_total / ep_count)

    per_dim = {
        name: round(float(dim_sum[idx] / dim_count), 6)
        for idx, name in enumerate(ARM_NAMES)
    }
    chunk_curve = (
        [
            round(float(step_sum[t] / step_count[t]), 6) if step_count[t] > 0 else 0.0
            for t in range(len(step_sum))
        ]
        if step_sum is not None and step_count is not None
        else []
    )
    return {
        "mean": round(sum(episode_losses) / len(episode_losses), 6),
        "max": round(max(episode_losses), 6),
        "min": round(min(episode_losses), 6),
        "per_dim_l1": per_dim,
        "joints_mean_l1": round(float(dim_sum[:6].sum() / (6.0 * dim_count)), 6),
        "gripper_l1": round(float(dim_sum[6] / dim_count), 6),
        "chunk_step_l1": chunk_curve,
        "action_smoothness": round(
            sum(smoothness_vals) / len(smoothness_vals), 6
        )
        if smoothness_vals
        else 0.0,
    }


def _make_output_dir(parent: Path, task: str) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M")
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", task) or "eval"
    out = parent / f"{stamp}_eval_{safe}"
    seq = 1
    while out.exists():
        seq += 1
        out = parent / f"{stamp}_eval_{safe}_{seq}"
    return out


def run_offline_eval(
    config_path: Path | str,
    *,
    run_override: str | Path | None = None,
    device: str = "auto",
    batch_size: int = 16,
    allow_train: bool = False,
    plan_only: bool = False,
) -> dict[str, Any]:
    """Evaluate one or more checkpoints on held-out episodes, caching datasets across ckpts."""
    if batch_size <= 0:
        raise ValidationError(f"batch_size 必须是正整数，当前为 {batch_size}")

    cfg = load_eval_experiment(config_path, run_override=run_override, allow_train_override=allow_train)
    run_dir = resolve_run_dir(cfg, run_override)
    checkpoints = resolve_checkpoints(run_dir, cfg.checkpoint)
    manifest_info = check_against_manifest(run_dir, cfg.episodes, cfg.allow_train_episodes)
    out_dir = _make_output_dir(cfg.output_parent, run_dir.name)

    train_eps: tuple[int, ...] = ()
    if cfg.train_episodes == "rest":
        train_eps = tuple(i for i in range(cfg.dataset.total_episodes) if i not in set(cfg.episodes))
        if not train_eps:
            raise ValidationError("train_episodes='rest' 为空（episodes 已覆盖全部集）")
    elif isinstance(cfg.train_episodes, tuple):
        train_eps = cfg.train_episodes

    if plan_only:
        return {
            "plan_only": True,
            "run": str(run_dir),
            "dataset_root": str(cfg.dataset.root),
            "episodes": list(cfg.episodes),
            "train_episodes": list(train_eps),
            "checkpoints": checkpoints,
            "manifest": manifest_info,
            "output_dir": str(out_dir),
        }

    from lerobot.datasets.factory import resolve_delta_timestamps
    from lerobot.datasets.lerobot_dataset import LeRobotDataset, LeRobotDatasetMetadata

    ds_meta = LeRobotDatasetMetadata("local/eval", root=str(cfg.dataset.root))
    dataset_cache: dict[tuple, LeRobotDataset] = {}

    def get_dataset(policy_cfg: Any, eps: tuple[int, ...], rename_map: dict[str, str]) -> LeRobotDataset:
        deltas = resolve_delta_timestamps(policy_cfg, ds_meta, rename_map=rename_map or None)
        key = _dataset_cache_key(policy_cfg, eps, deltas, rename_map)
        if key not in dataset_cache:
            dataset_cache[key] = LeRobotDataset(
                "local/eval",
                root=str(cfg.dataset.root),
                episodes=list(eps),
                delta_timestamps=deltas,
            )
        return dataset_cache[key]

    results: list[dict[str, Any]] = []
    model_info: dict[str, Any] | None = None

    for ckpt in checkpoints:
        runner = PolicyRunner.from_pretrained(ckpt["path"], device=device, ds_meta=ds_meta)
        policy_cfg = runner.policy.config
        if model_info is None:
            model_info = {
                "policy_type": runner.policy_type,
                "params_m": round(sum(p.numel() for p in runner.policy.parameters()) / 1e6, 2),
                "chunk_size": runner.chunk_size,
                "n_action_steps": runner.n_action_steps,
            }

        eval_ds = get_dataset(policy_cfg, cfg.episodes, runner.rename_map)
        row: dict[str, Any] = {
            "checkpoint": ckpt,
            "loss": _evaluate_group(
                runner,
                eval_ds,
                cfg.episodes,
                batch_size,
                check_roundtrip=True,
            ),
        }
        if train_eps:
            train_ds = get_dataset(policy_cfg, train_eps, runner.rename_map)
            row["loss_train"] = _evaluate_group(
                runner,
                train_ds,
                train_eps,
                batch_size,
                check_roundtrip=False,
            )
        results.append(row)

    payload = {
        "schema_version": 5,
        "kind": "offline",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "run": str(run_dir),
        "manifest": manifest_info,
        "model": model_info,
        "dataset": {
            "root": str(cfg.dataset.root),
            "episodes": list(cfg.episodes),
            "train_episodes": list(train_eps),
        },
        "dataset_loads": len(dataset_cache),
        "results": results,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = out_dir / "offline_metrics.json"
    metrics_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    payload["metrics_path"] = str(metrics_path)
    return payload
