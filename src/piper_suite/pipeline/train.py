"""Training pipeline: dataset gate, split resolution, config rendering, and manifest."""

from __future__ import annotations

import codecs
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from piper_suite.config.experiment import (
    STEPS_PER_EPISODE,
    TrainExperimentConfig,
    load_train_experiment,
    render_lerobot_train_config,
)
from piper_suite.data.validate import validate_dataset
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.specs import STANDARD_FEATURE_KEYS


@dataclass(frozen=True)
class TrainPlan:
    """Resolved training plan prior to launching ``lerobot-train``."""

    config: TrainExperimentConfig
    train_episodes: tuple[int, ...]
    eval_episodes: tuple[int, ...]
    exclude_episodes: tuple[int, ...]
    eval_split: float
    steps: int
    accelerate_precision: str | None
    use_amp: bool
    output_dir: Path
    resolved_config: dict[str, Any]


def _episode_task_map(root: Path) -> dict[int, str]:
    episodes_dir = root / "meta" / "episodes"
    parquet_files = sorted(episodes_dir.rglob("*.parquet")) if episodes_dir.is_dir() else []
    if parquet_files:
        import pyarrow.dataset as pa_dataset

        table = pa_dataset.dataset(parquet_files, format="parquet").to_table(
            columns=["episode_index", "tasks"]
        )
        mapping: dict[int, str] = {}
        for ep_idx, tasks in zip(
            table["episode_index"].to_pylist(),
            table["tasks"].to_pylist(),
            strict=True,
        ):
            mapping[int(ep_idx)] = str(tasks[0]) if tasks else ""
        return mapping

    jsonl_path = root / "meta" / "piper_episodes.jsonl"
    if jsonl_path.is_file():
        mapping = {}
        for line in jsonl_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            mapping[int(row["episode_index"])] = str(row.get("task") or "")
        return mapping
    return {}


def _resolve_lerobot_split(
    cfg: TrainExperimentConfig,
) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...], float]:
    dataset_cfg = cfg.lerobot_config.get("dataset") or {}
    raw_eps = dataset_cfg.get("episodes")
    base = list(raw_eps) if raw_eps is not None else list(range(cfg.dataset.total_episodes))
    exclude = tuple(sorted(set(dataset_cfg.get("exclude_episodes") or ())))
    excl_set = set(exclude)
    selected = [int(ep) for ep in base if int(ep) not in excl_set]
    if not selected:
        raise ValidationError("过滤 dataset.exclude_episodes 后训练集为空")

    eval_split = float(dataset_cfg.get("eval_split") or 0.0)
    if eval_split == 0.0:
        return tuple(selected), (), exclude, 0.0

    task_map = _episode_task_map(cfg.dataset.root)
    task_to_eps: dict[str, list[int]] = {}
    for ep in selected:
        task_to_eps.setdefault(task_map.get(ep, ""), []).append(ep)

    train_eps: list[int] = []
    eval_eps: list[int] = []
    for eps in task_to_eps.values():
        n_eval = math.ceil(len(eps) * eval_split)
        train_eps.extend(eps[: len(eps) - n_eval])
        eval_eps.extend(eps[len(eps) - n_eval :])
    if not train_eps:
        raise ValidationError(
            f"dataset.eval_split={eval_split} 切分后训练集为空（可用集数={len(selected)}）"
        )
    return tuple(train_eps), tuple(eval_eps), exclude, eval_split


def resolve_mixed_precision(
    precision: str,
    device: str,
    *,
    cuda_available: bool | None = None,
    bf16_supported: bool | None = None,
) -> tuple[str | None, bool]:
    """Resolve Accelerate mixed precision and ``use_amp`` without hardcoding ``bf16``."""
    import torch

    has_cuda = bool(torch.cuda.is_available()) if cuda_available is None else cuda_available
    has_bf16 = (
        bool(torch.cuda.is_bf16_supported())
        if (bf16_supported is None and has_cuda)
        else bool(bf16_supported)
    )
    req = precision.strip().lower()
    dev = device.strip().lower()

    if req == "fp32" or dev == "cpu" or (dev == "auto" and not has_cuda):
        if req in {"bf16", "fp16"} and (dev == "cpu" or not has_cuda):
            raise ValidationError(f"precision={req} 需要 CUDA，但当前运行设备为 cpu/无可用 GPU")
        return None, False

    if not has_cuda:
        if req in {"bf16", "fp16"}:
            raise ValidationError(f"precision={req} 需要 CUDA，但当前环境 CUDA 不可用")
        return None, False

    if req == "auto":
        return ("bf16", True) if has_bf16 else ("fp16", True)
    if req == "bf16":
        if not has_bf16:
            raise ValidationError("当前 GPU/PyTorch 不支持 bf16，请改用 precision=fp16 或 auto")
        return "bf16", True
    if req == "fp16":
        return "fp16", True
    raise ValidationError(f"不支持的 precision：{precision!r}")


def _unique_output_dir(parent: Path, task_name: str) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M")
    candidate = parent / f"{stamp}_{task_name}"
    seq = 1
    while candidate.exists():
        seq += 1
        candidate = parent / f"{stamp}_{task_name}_{seq}"
    return candidate


def _validate_training_dataset(root: Path) -> None:
    report = validate_dataset(root)
    if not report.ok:
        raise ValidationError("训练前数据集校验未通过：" + "；".join(report.issues))

    info = json.loads((root / "meta" / "info.json").read_text(encoding="utf-8"))
    features = set(info.get("features") or {})
    missing = sorted(STANDARD_FEATURE_KEYS - features)
    if missing:
        raise ValidationError(f"数据集缺少标准特征 {missing}：{root}")


def prepare_training_run(
    config_path: Path | str,
    *,
    dataset_root_override: str | Path | None = None,
    output_parent_override: str | Path | None = None,
    task_name_override: str | None = None,
    steps_override: int | None = None,
    batch_size_override: int | None = None,
    precision_override: str | None = None,
    cuda_available: bool | None = None,
    bf16_supported: bool | None = None,
) -> TrainPlan:
    """Validate dataset, resolve stratified split, and render ``lerobot-train`` config."""
    cfg = load_train_experiment(
        config_path,
        dataset_root_override=dataset_root_override,
        output_parent_override=output_parent_override,
        task_name_override=task_name_override,
        steps_override=steps_override,
        batch_size_override=batch_size_override,
        precision_override=precision_override,
    )
    _validate_training_dataset(cfg.dataset.root)

    train_eps, eval_eps, exclude_eps, eval_split = _resolve_lerobot_split(cfg)

    device_str = str((cfg.lerobot_config.get("policy") or {}).get("device") or "auto")
    accel_prec, use_amp = resolve_mixed_precision(
        cfg.precision,
        device_str,
        cuda_available=cuda_available,
        bf16_supported=bf16_supported,
    )

    out_dir = _unique_output_dir(cfg.output_parent, cfg.train_task_name)
    train_out = out_dir / "train_out"
    rendered = render_lerobot_train_config(
        cfg,
        output_dir=train_out,
        use_amp=use_amp,
        effective_train_episodes=len(train_eps),
    )
    steps = int(rendered["steps"]) if rendered.get("steps") else len(train_eps) * STEPS_PER_EPISODE

    return TrainPlan(
        config=cfg,
        train_episodes=train_eps,
        eval_episodes=eval_eps,
        exclude_episodes=exclude_eps,
        eval_split=eval_split,
        steps=steps,
        accelerate_precision=accel_prec,
        use_amp=use_amp,
        output_dir=out_dir,
        resolved_config=rendered,
    )


def _git_info(repo_root: Path | None) -> dict[str, object]:
    if repo_root is None:
        return {"commit": "", "dirty": False}
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
        )
        return {"commit": commit, "dirty": dirty}
    except OSError:
        return {"commit": "", "dirty": False}


def _torch_info() -> dict[str, object]:
    import torch

    info: dict[str, object] = {
        "version": torch.__version__,
        "cuda_build": torch.version.cuda,
        "cuda_available": bool(torch.cuda.is_available()),
    }
    if torch.cuda.is_available():
        info["gpu"] = torch.cuda.get_device_name(0)
    return info


def _lerobot_train_bin() -> str:
    candidate = Path(sys.executable).parent / "lerobot-train"
    return str(candidate) if candidate.is_file() else "lerobot-train"


def _run_and_tee(cmd: list[str], env: dict[str, str], log_path: Path) -> int:
    """Run ``cmd``, streaming stdout/stderr chunks (including ``\\r`` bars) to console and ``log_path``."""
    child_env = dict(env)
    child_env.setdefault("PYTHONUNBUFFERED", "1")
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    with log_path.open("w", encoding="utf-8", newline="") as log_file:
        proc = subprocess.Popen(
            cmd,
            env=child_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        assert proc.stdout is not None
        fd = proc.stdout.fileno()
        try:
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                text = decoder.decode(chunk)
                if text:
                    sys.stdout.write(text)
                    sys.stdout.flush()
                    log_file.write(text)
                    log_file.flush()
            tail = decoder.decode(b"", final=True)
            if tail:
                sys.stdout.write(tail)
                sys.stdout.flush()
                log_file.write(tail)
                log_file.flush()
            return int(proc.wait())
        except KeyboardInterrupt:
            proc.wait()
            raise


def run_training(
    config_path: Path | str,
    *,
    dataset_root_override: str | Path | None = None,
    output_parent_override: str | Path | None = None,
    task_name_override: str | None = None,
    steps_override: int | None = None,
    batch_size_override: int | None = None,
    precision_override: str | None = None,
    plan_only: bool = False,
    repo_root: Path | None = None,
    trainer_fn: Callable[[Path, dict[str, str], Path], int] | None = None,
) -> dict[str, Any]:
    """Execute training run and write immutable ``train_manifest.json``."""
    plan = prepare_training_run(
        config_path,
        dataset_root_override=dataset_root_override,
        output_parent_override=output_parent_override,
        task_name_override=task_name_override,
        steps_override=steps_override,
        batch_size_override=batch_size_override,
        precision_override=precision_override,
    )
    if plan_only:
        return {
            "plan_only": True,
            "train_task_name": plan.config.train_task_name,
            "task_name": plan.config.train_task_name,
            "policy_type": plan.config.policy_type,
            "dataset_root": str(plan.config.dataset.root),
            "train_episodes": list(plan.train_episodes),
            "eval_episodes": list(plan.eval_episodes),
            "exclude_episodes": list(plan.exclude_episodes),
            "eval_split": plan.eval_split,
            "steps": plan.steps,
            "batch_size": plan.config.batch_size,
            "precision": plan.accelerate_precision or "fp32",
            "output_dir": str(plan.output_dir),
        }

    plan.output_dir.mkdir(parents=True, exist_ok=False)
    experiment_copy_path = plan.output_dir / "experiment_config.yaml"
    shutil.copy2(Path(config_path).resolve(), experiment_copy_path)
    resolved_path = plan.output_dir / "resolved_config.yaml"
    resolved_path.write_text(
        yaml.safe_dump(plan.resolved_config, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    env = dict(os.environ)
    for proxy_key in ("ALL_PROXY", "all_proxy"):
        if str(env.get(proxy_key, "")).startswith("socks://"):
            env.pop(proxy_key, None)
    if plan.accelerate_precision:
        env["ACCELERATE_MIXED_PRECISION"] = plan.accelerate_precision
    else:
        env.pop("ACCELERATE_MIXED_PRECISION", None)

    train_log = plan.output_dir / "train.log"
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    if trainer_fn is None:
        print(f"[train] 启动 lerobot-train，日志同步写入：{train_log}", flush=True)
        exit_code = _run_and_tee(
            [_lerobot_train_bin(), f"--config_path={resolved_path}"],
            env,
            train_log,
        )
    else:
        exit_code = int(trainer_fn(resolved_path, env, train_log))

    finished_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    manifest = {
        "schema_version": 2,
        "train_task_name": plan.config.train_task_name,
        "task_name": plan.config.train_task_name,
        "policy_type": plan.config.policy_type,
        "config": str(Path(config_path).resolve()),
        "experiment_config": str(experiment_copy_path),
        "resolved_config": str(resolved_path),
        "dataset_root": str(plan.config.dataset.root),
        "dataset": {
            "episodes": plan.config.dataset.total_episodes,
            "frames": plan.config.dataset.total_frames,
            "codebase_version": plan.config.dataset.codebase_version,
            "train_episodes": list(plan.train_episodes),
            "eval_episodes": list(plan.eval_episodes),
            "exclude_episodes": list(plan.exclude_episodes),
            "eval_split": plan.eval_split,
        },
        "train": {
            "steps": plan.steps,
            "batch_size": plan.config.batch_size,
            "precision": plan.accelerate_precision or "fp32",
            "use_amp": plan.use_amp,
        },
        "output_dir": str(plan.output_dir),
        "train_output": str(plan.output_dir / "train_out"),
        "train_log": str(train_log),
        "git": _git_info(repo_root),
        "torch": _torch_info(),
        "started_at": started_at,
        "finished_at": finished_at,
        "exit_code": exit_code,
    }
    manifest_path = plan.output_dir / "train_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if exit_code != 0:
        raise RuntimeFailure(f"lerobot-train 失败（退出码 {exit_code}），日志：{train_log}")
    return manifest


def run_smoke_training(
    dataset_root: Path | str,
    *,
    steps: int = 20,
    device: str = "cpu",
    batch_size: int = 2,
    repo_id: str | None = None,
    output_dir: Path | str | None = None,
    output_parent: Path | str = "runs",
    captures_dir: Path | str | None = None,
    plan_only: bool = False,
    trainer_fn: Callable[[list[str], dict[str, str]], int] | None = None,
) -> dict[str, Any]:
    """Run a short smoke training job directly from a validated dataset root (no YAML needed)."""
    if steps <= 0:
        raise ValidationError(f"--steps 必须是正整数，当前为 {steps}")
    if batch_size <= 0:
        raise ValidationError(f"--batch-size 必须是正整数，当前为 {batch_size}")

    root = Path(dataset_root).expanduser().resolve()
    _validate_training_dataset(root)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    parent_dir = captures_dir if captures_dir is not None else output_parent
    out = (
        Path(output_dir).expanduser().resolve()
        if output_dir is not None
        else Path(parent_dir).expanduser().resolve() / f"train_smoke_{stamp}"
    )
    train_out = out / "train_out"
    ds_repo_id = repo_id or f"local/smoke_{root.name}"
    resolved_device = device.strip().lower()
    if resolved_device == "auto":
        import torch

        resolved_device = "cuda" if torch.cuda.is_available() else "cpu"

    cmd = [
        _lerobot_train_bin(),
        f"--dataset.repo_id={ds_repo_id}",
        f"--dataset.root={root}",
        "--dataset.use_imagenet_stats=false",
        "--policy.type=act",
        f"--policy.device={resolved_device}",
        "--policy.repo_id=local/smoke",
        "--policy.push_to_hub=false",
        f"--output_dir={train_out}",
        f"--steps={steps}",
        f"--batch_size={batch_size}",
        "--num_workers=0",
        "--save_checkpoint=false",
        "--trackio.enable=false",
    ]
    if plan_only:
        return {
            "plan_only": True,
            "dataset_root": str(root),
            "output_dir": str(out),
            "steps": steps,
            "device": resolved_device,
            "batch_size": batch_size,
            "command": cmd,
        }

    out.mkdir(parents=True, exist_ok=True)
    train_log = out / "train.log"
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    env = dict(os.environ)
    env.pop("ACCELERATE_MIXED_PRECISION", None)
    if trainer_fn is None:
        print(f"[train-smoke] 启动 lerobot-train，日志同步写入：{train_log}", flush=True)
        exit_code = _run_and_tee(cmd, env, train_log)
    else:
        exit_code = int(trainer_fn(cmd, env))

    finished_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    manifest = {
        "dataset_root": str(root),
        "output_dir": str(out),
        "train_output": str(train_out),
        "train_log": str(train_log),
        "command": cmd,
        "steps": steps,
        "device": resolved_device,
        "batch_size": batch_size,
        "started_at": started_at,
        "finished_at": finished_at,
        "exit_code": exit_code,
    }
    (out / "smoke_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if exit_code != 0:
        raise RuntimeFailure(f"训练烟测失败（退出码 {exit_code}），日志：{train_log}")
    return manifest
