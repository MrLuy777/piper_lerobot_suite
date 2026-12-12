"""离线评估：在留出集上评估一个或多个 checkpoint。

docs: docs/命令参考/run-eval-offline.md

用法：
    eval_offline.py --config <eval.yaml> [--run <训练产物目录>] [--allow-train]
                    [--device cpu|cuda] [--batch-size N] [--passes N] [--plan]

设计约束（与 docs/02_模型训练/03_离线评估.md 对齐）：
  1. 评估在训练之外跑，不改训练循环；
  2. 归一化统计量取自 checkpoint 自带的 processor，不从评估集重算；
  3. 按执行窗口评估——实机真实执行的是 n_action_steps 步，chunk 其余只作诊断；
  4. 评估集与 manifest 的 train_episodes 有交集时报错，除非显式 --allow-train。

退出码：0 成功；1 运行期失败；2 用法错误；3 配置或校验不合法。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import yaml

CONFIG_KEYS = {
    "mode",
    "run",
    "checkpoint",
    "dataset_root",
    "episodes",
    "allow_train_episodes",
    "output_parent",
}
CHECKPOINT_RE = re.compile(r"^\d+$")


class ConfigError(ValueError):
    """配置或校验不合法，对应退出码 3。"""


def _fail(message: str, code: int = 3) -> int:
    print(message, file=sys.stderr)
    return code


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _absolute(value: object, label: str) -> Path:
    if not value:
        raise ConfigError(f"{label} 不能为空")
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        raise ConfigError(f"{label} 必须是绝对路径：{path}")
    return path


def _dataset_meta(root: Path) -> dict:
    info = root / "meta" / "info.json"
    if not info.is_file():
        raise ConfigError(f"不是 LeRobot 数据集根（缺 meta/info.json）：{root}")
    try:
        data = json.loads(info.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"meta/info.json 不是合法 JSON：{exc}") from exc
    episodes = int(data.get("total_episodes") or 0)
    if episodes <= 0:
        raise ConfigError(f"meta/info.json 的 total_episodes 无效：{episodes}")
    return {"episodes": episodes, "frames": int(data.get("total_frames") or 0), "fps": float(data.get("fps") or 0)}


def load_config(path: Path) -> tuple[dict, dict]:
    """读并校验评估配置。返回 (config, dataset_meta)。"""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"读取失败：{exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 语法错误：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} 顶层必须是映射")

    unknown = sorted(set(data) - CONFIG_KEYS)
    if unknown:
        raise ConfigError(f"未知字段 {unknown}，只接受 {sorted(CONFIG_KEYS)}")
    if data.get("mode") != "eval":
        raise ConfigError(f"mode 必须是 eval，当前为 {data.get('mode')!r}（这是训练配置？）")

    root = _absolute(data.get("dataset_root"), "dataset_root")
    meta = _dataset_meta(root)

    episodes = data.get("episodes")
    if not isinstance(episodes, list) or not episodes:
        raise ConfigError("episodes 必须是非空整数列表")
    if any(not isinstance(item, int) or isinstance(item, bool) for item in episodes):
        raise ConfigError(f"episodes 必须是整数列表，当前为 {episodes!r}")
    episodes = sorted(set(episodes))
    bad = [item for item in episodes if item < 0 or item >= meta["episodes"]]
    if bad:
        raise ConfigError(f"episodes 越界 {bad}，有效范围 0..{meta['episodes'] - 1}")

    checkpoint = str(data.get("checkpoint") or "").strip()
    if not checkpoint:
        raise ConfigError("checkpoint 不能为空（latest | all | 步数 | 绝对路径）")

    return (
        {
            "mode": "eval",
            "run": str(data.get("run") or "").strip(),
            "checkpoint": checkpoint,
            "dataset_root": root,
            "episodes": episodes,
            "allow_train_episodes": bool(data.get("allow_train_episodes") or False),
            "output_parent": _absolute(data.get("output_parent"), "output_parent"),
        },
        meta,
    )


def resolve_run(config: dict, override: str | None) -> Path:
    raw = override or config["run"]
    if not raw:
        raise ConfigError("配置里没有 run，且命令行没给 --run")
    run = Path(str(raw)).expanduser()
    if not run.is_absolute():
        raise ConfigError(f"run 必须是绝对路径：{run}")
    ckpt_root = run / "train_out" / "checkpoints"
    if not ckpt_root.is_dir():
        raise ConfigError(f"run 下没有 train_out/checkpoints：{run}")
    return run


def resolve_checkpoints(run: Path, spec: str) -> list[dict]:
    ckpt_root = run / "train_out" / "checkpoints"

    def describe(path: Path, label: str) -> dict:
        pretrained = path / "pretrained_model"
        if not pretrained.is_dir():
            if (path / "config.json").is_file():
                pretrained = path
            else:
                raise ConfigError(f"checkpoint 缺 pretrained_model：{path}")
        name = path.name
        return {
            "label": label,
            "step": int(name) if name.isdigit() else None,
            "path": str(pretrained.resolve()),
        }

    if spec == "latest":
        last = ckpt_root / "last"
        if not last.exists():
            raise ConfigError(f"没有 last 指针：{last}")
        # 软链会随新训练移动，记录解析后的真实目录，否则溯源会断
        return [describe(Path(last).resolve(), "latest")]

    if spec == "all":
        steps = sorted((d for d in ckpt_root.iterdir() if d.is_dir() and d.name.isdigit()), key=lambda d: int(d.name))
        if not steps:
            raise ConfigError(f"没有可评估的 checkpoint：{ckpt_root}")
        return [describe(d, d.name) for d in steps]

    if CHECKPOINT_RE.match(spec):
        candidate = ckpt_root / f"{int(spec):06d}"
        if not candidate.is_dir():
            raise ConfigError(f"checkpoint 不存在：{candidate}")
        return [describe(candidate, spec)]

    path = Path(spec).expanduser()
    if not path.is_absolute():
        raise ConfigError(f"checkpoint 写绝对路径，或用 latest/all/步数：{spec}")
    if not path.exists():
        raise ConfigError(f"checkpoint 不存在：{path}")
    return [describe(path, path.name)]


def check_against_manifest(run: Path, config: dict, allow_train: bool) -> dict:
    """评估集与训练集冲突时报错；数据集不同只记录，不拦。"""
    manifest_path = run / "train_manifest.json"
    result = {
        "path": str(manifest_path),
        "checked": False,
        "root_matches": None,
        "train_episodes": None,
        "overlap": [],
        "leakage": False,
    }
    if not manifest_path.is_file():
        print(f"[警告] 找不到 {manifest_path}，跳过冲突校验", file=sys.stderr)
        return result

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[警告] manifest 读不动（{exc}），跳过冲突校验", file=sys.stderr)
        return result

    dataset = manifest.get("dataset") or {}
    train_episodes = dataset.get("train_episodes")
    if not isinstance(train_episodes, list):
        print("[警告] manifest 里没有 train_episodes 列表，跳过冲突校验", file=sys.stderr)
        return result

    result["checked"] = True
    result["train_episodes"] = train_episodes
    result["root_matches"] = str(manifest.get("dataset_root") or "") == str(config["dataset_root"])
    overlap = sorted(set(config["episodes"]) & set(train_episodes))
    result["overlap"] = overlap
    if overlap and not allow_train:
        raise ConfigError(
            f"评估集与训练集重叠 {overlap}：这些集模型训练时见过，成功率/误差不能当泛化结果。"
            "确认要评训练集请加 --allow-train。"
        )
    result["leakage"] = bool(overlap)
    return result


def _make_output_dir(parent: Path, task: str) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M")
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", task) or "eval"
    out = parent / f"{stamp}_eval_{safe}"
    sequence = 1
    while out.exists():
        sequence += 1
        out = parent / f"{stamp}_eval_{safe}_{sequence}"
    return out


def evaluate(config: dict, meta: dict, run: Path, checkpoints: list[dict], args) -> dict:
    """跑评估。torch / lerobot 只在这里导入，--plan 不需要它们。"""
    import torch
    from lerobot.datasets.factory import resolve_delta_timestamps
    from lerobot.datasets.lerobot_dataset import LeRobotDataset, LeRobotDatasetMetadata
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.factory import make_pre_post_processors
    from lerobot.utils.constants import ACTION

    root = config["dataset_root"]
    episodes = config["episodes"]
    results = []

    # checkpoint 里存的 device 可能是 cuda；没卡时退回 cpu，否则 processor 连实例化都过不去
    device = args.device
    if device is None and not torch.cuda.is_available():
        device = "cpu"
        print("[警告] CUDA 不可用，评估改用 cpu")

    for ckpt in checkpoints:
        print(f"[评估] {ckpt['label']} → {ckpt['path']}")
        policy = ACTPolicy.from_pretrained(ckpt["path"])
        if device:
            policy = policy.to(device)
            policy.config.device = device
        overrides = {"device_processor": {"device": device}} if device else {}
        pre, post = make_pre_post_processors(
            policy.config,
            pretrained_path=ckpt["path"],
            preprocessor_overrides=overrides,
            postprocessor_overrides=overrides,
        )

        ds_meta = LeRobotDatasetMetadata("local/eval", root=str(root))
        delta = resolve_delta_timestamps(policy.config, ds_meta)
        dataset = LeRobotDataset(
            "local/eval",
            root=str(root),
            episodes=episodes,
            delta_timestamps=delta,
        )

        n_steps = int(policy.config.n_action_steps)
        chunk = int(policy.config.chunk_size)
        frame_index = [int(item) for item in dataset.hf_dataset["frame_index"]]
        replans = [index for index, frame in enumerate(frame_index) if frame % n_steps == 0]
        if not replans:
            raise RuntimeError("评估集里没有重规划点（frame_index % n_action_steps 全不为 0）")

        keys = [*policy.config.input_features, ACTION, "action_is_pad"]
        totals = {
            "l1_train": 0.0,
            "kl_train": 0.0,
            "l1_eval_sum": 0.0,
            "l1_eval_count": 0.0,
            "mae": torch.zeros(7, dtype=torch.float64),
            "hold_mae": torch.zeros(7, dtype=torch.float64),
            "by_horizon": torch.zeros(n_steps, dtype=torch.float64),
            "by_horizon_count": torch.zeros(n_steps, dtype=torch.float64),
        }
        valid_frames = 0
        roundtrip_max = 0.0

        for start in range(0, len(replans), args.batch_size):
            batch_indices = replans[start : start + args.batch_size]
            items = [dataset[index] for index in batch_indices]
            raw = {key: torch.stack([item[key] for item in items]) for key in keys}
            processed = pre(raw)

            # 评估模式（z=0、dropout 关）下的确定性重建误差，这是部署时真正发生的事
            with torch.inference_mode():
                pred_norm = policy.predict_action_chunk(processed)
                diff = (pred_norm - processed[ACTION]).abs()
                mask = (~processed["action_is_pad"]).unsqueeze(-1).float()
                totals["l1_eval_sum"] += float((diff * mask).sum())
                totals["l1_eval_count"] += float(mask.sum())

                # 官方口径的 loss 需要 VAE 分支，而 LeRobot 的 ACT 只在 train() 下才跑它
                policy.train()
                try:
                    for _ in range(args.passes):
                        _, loss_dict = policy.forward(processed)
                        totals["l1_train"] += float(loss_dict["l1_loss"])
                        totals["kl_train"] += float(loss_dict.get("kld_loss") or 0.0)
                finally:
                    policy.eval()

            # 反归一化回真实单位，与留出集真值比较
            pred = post(pred_norm.cpu())
            gt = raw[ACTION].float()
            hold = raw["observation.state"].float().unsqueeze(1).expand(-1, chunk, -1)

            # 自检：真值走一遍 normalize → unnormalize 必须还原
            roundtrip = (post(processed[ACTION].cpu()) - gt).abs().max().item()
            roundtrip_max = max(roundtrip_max, roundtrip)

            valid = ~raw["action_is_pad"].bool()
            exec_valid = valid.clone()
            exec_valid[:, n_steps:] = False

            weight = exec_valid.float().unsqueeze(-1)
            totals["mae"] += ((pred - gt).abs() * weight).sum(dim=(0, 1)).double()
            totals["hold_mae"] += ((hold - gt).abs() * weight).sum(dim=(0, 1)).double()
            valid_frames += int(exec_valid.sum())

            for horizon in range(n_steps):
                column = valid[:, horizon]
                if not bool(column.any()):
                    continue
                error = (pred[:, horizon, :] - gt[:, horizon, :]).abs()
                totals["by_horizon"][horizon] += error[column].sum().double()
                totals["by_horizon_count"][horizon] += column.sum() * error.shape[-1]

        if valid_frames == 0:
            raise RuntimeError("没有有效的执行窗口样本（全被 action_is_pad 掩掉）")

        mae = (totals["mae"] / valid_frames).tolist()
        hold_mae = (totals["hold_mae"] / valid_frames).tolist()
        counts = totals["by_horizon_count"].clamp(min=1.0)
        by_horizon = (totals["by_horizon"] / counts).tolist()

        # 逐关节算比值再平均：不同关节量纲不同，先各自归一化
        ratios = [
            model / freeze
            for model, freeze in zip(mae, hold_mae, strict=True)
            if freeze > 1e-9
        ]
        passes = args.passes * max(1, (len(replans) + args.batch_size - 1) // args.batch_size)
        results.append(
            {
                "checkpoint": ckpt,
                "execution": {"chunk_size": chunk, "n_action_steps": n_steps, "replan_points": len(replans)},
                # 部署时真实发生的预测（z=0、dropout 关、BN 用 running stats）
                "prediction": {
                    "l1_eval": totals["l1_eval_sum"] / max(totals["l1_eval_count"], 1.0),
                    "mae": mae,
                    "hold_mae": hold_mae,
                    "hold_ratio": (sum(ratios) / len(ratios)) if ratios else None,
                    "mae_by_horizon": by_horizon,
                },
                # 训练目标本身：VAE 的 z 来自后验（用到真值 action），是自编码误差，
                # 只能和 train.log 对账，不能当预测能力
                "vae_recon": {
                    "l1": totals["l1_train"] / passes,
                    "kl": totals["kl_train"] / passes,
                    "total": (totals["l1_train"] + policy.config.kl_weight * totals["kl_train"]) / passes,
                    "passes": args.passes,
                },
                "probes": {"norm_roundtrip_max": roundtrip_max, "valid_windows": valid_frames},
            }
        )
        ratio = results[-1]["prediction"]["hold_ratio"]
        ratio_text = f"{ratio:.3f}" if ratio is not None else "n/a"
        print(
            f"  l1(z=0)={results[-1]['prediction']['l1_eval']:.4f}"
            f"  hold_ratio={ratio_text}"
            f"  vae_recon={results[-1]['vae_recon']['l1']:.4f}"
            f"  roundtrip={roundtrip_max:.2e}"
        )

    return {
        "schema_version": 1,
        "kind": "offline",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "run": str(run),
        "dataset": {
            "root": str(root),
            "episodes": episodes,
            "total_episodes": meta["episodes"],
            "fps": meta["fps"],
        },
        "results": results,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="ACT 离线评估")
    parser.add_argument("--config", required=True, help="评估配置（configs/eval/*.yaml）")
    parser.add_argument("--run", default=None, help="覆盖配置里的 run（train+eval 时由训练脚本注入）")
    parser.add_argument("--allow-train", action="store_true", help="允许评估集与训练集重叠")
    parser.add_argument("--device", default=None, help="覆盖 checkpoint 里的 device（如 cpu）")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--passes", type=int, default=3, help="loss 前向次数，取均值以削掉 VAE 采样噪声")
    parser.add_argument("--plan", action="store_true", help="只打印解析结果，不加载模型")
    args = parser.parse_args(argv)
    if args.batch_size <= 0 or args.passes <= 0:
        return _fail("--batch-size 与 --passes 必须是正整数", 2)

    config_path = Path(args.config).expanduser()
    if not config_path.is_absolute():
        config_path = Path.cwd() / config_path
    if not config_path.is_file():
        return _fail(f"评估配置不存在：{config_path}", 2)

    try:
        config, meta = load_config(config_path)
        run = resolve_run(config, args.run)
        checkpoints = resolve_checkpoints(run, config["checkpoint"])
        manifest = check_against_manifest(run, config, args.allow_train)
        task = run.name
        out_dir = _make_output_dir(config["output_parent"], task)
    except ConfigError as exc:
        return _fail(f"[错误] {exc}", 3)

    print(f"[piper] 评估配置：{config_path}")
    print(f"[piper] run：{run}")
    print(f"[piper] 数据集：{config['dataset_root']}（{meta['episodes']} 集 / {meta['fps']:g} fps）")
    print(f"[piper] 评估集：{config['episodes']}")
    print(f"[piper] checkpoint：{config['checkpoint']} → {[c['path'] for c in checkpoints]}")
    print(f"[piper] manifest 校验：checked={manifest['checked']} 重叠={manifest['overlap']}")
    if not manifest["root_matches"] and manifest["checked"]:
        print("[警告] 评估数据集与训练数据集不同（跨布局评测？），结果按这个口径记录", file=sys.stderr)
    print(f"[piper] 输出目录：{out_dir}")

    if args.plan:
        print("[piper] 计划模式：不加载模型、不创建目录。")
        return 0

    try:
        payload = evaluate(config, meta, run, checkpoints, args)
    except Exception as exc:  # noqa: BLE001 - 评估失败统一报一条，保留栈给调试
        import traceback

        traceback.print_exc()
        return _fail(f"[错误] 评估失败：{exc}", 1)

    payload["config"] = {"path": str(config_path), "sha256": _sha256(config_path)}
    payload["manifest"] = {**manifest, "path": str(manifest["path"])}
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "offline_metrics.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"OFFLINE_METRICS={out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
