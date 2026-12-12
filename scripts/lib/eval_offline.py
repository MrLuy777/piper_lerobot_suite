"""离线评估：在留出集上算推理 loss。

docs: docs/命令参考/run-eval-offline.md

用法：
    eval_offline.py --config <eval.yaml> [--run <训练产物目录>] [--allow-train]
                    [--device cpu|cuda] [--batch-size N] [--plan]

loss 的定义：`z=0`、eval 模式下的 chunk L1，归一化空间，按 `action_is_pad` 掩码。
它是部署时真实发生的预测误差，不是训练目标（训练目标里 VAE 的 z 取自后验，用了真值）。

退出码：0 成功；1 运行期失败；2 用法错误；3 配置或校验不合法。
"""

from __future__ import annotations

import argparse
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
    if not (run / "train_out" / "checkpoints").is_dir():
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
    result = {"checked": False, "overlap": [], "leakage": False}
    if not manifest_path.is_file():
        print(f"[警告] 找不到 {manifest_path}，跳过冲突校验", file=sys.stderr)
        return result

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[警告] manifest 读不动（{exc}），跳过冲突校验", file=sys.stderr)
        return result

    train_episodes = (manifest.get("dataset") or {}).get("train_episodes")
    if not isinstance(train_episodes, list):
        print("[警告] manifest 里没有 train_episodes 列表，跳过冲突校验", file=sys.stderr)
        return result

    result["checked"] = True
    overlap = sorted(set(config["episodes"]) & set(train_episodes))
    result["overlap"] = overlap
    if overlap and not allow_train:
        raise ConfigError(
            f"评估集与训练集重叠 {overlap}：这些集模型训练时见过，不能当泛化结果。"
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


def evaluate(config: dict, checkpoints: list[dict], args) -> dict:
    """跑评估。torch / lerobot 只在这里导入，--plan 不需要它们。"""
    import torch
    from lerobot.datasets.factory import resolve_delta_timestamps
    from lerobot.datasets.lerobot_dataset import LeRobotDataset, LeRobotDatasetMetadata
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.factory import make_pre_post_processors
    from lerobot.utils.constants import ACTION

    root = config["dataset_root"]
    episodes = config["episodes"]

    # checkpoint 里存的 device 可能是 cuda；没卡时退回 cpu
    device = args.device
    if device is None and not torch.cuda.is_available():
        device = "cpu"
        print("[警告] CUDA 不可用，评估改用 cpu")

    results = []
    model_info = None
    for ckpt in checkpoints:
        print(f"[评估] {ckpt['label']} \u2192 {ckpt['path']}")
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
        cfg = policy.config
        if model_info is None:
            model_info = {
                "params_m": round(sum(p.numel() for p in policy.parameters()) / 1e6, 2),
                "chunk_size": cfg.chunk_size,
                "n_action_steps": cfg.n_action_steps,
                "dim_model": cfg.dim_model,
                "latent_dim": cfg.latent_dim,
                "use_vae": cfg.use_vae,
                "kl_weight": cfg.kl_weight,
            }

        meta = LeRobotDatasetMetadata("local/eval", root=str(root))
        dataset = LeRobotDataset(
            "local/eval",
            root=str(root),
            episodes=episodes,
            delta_timestamps=resolve_delta_timestamps(cfg, meta),
        )
        keys = [*cfg.input_features, ACTION, "action_is_pad"]
        frame_index = [int(item) for item in dataset.hf_dataset["frame_index"]]
        replans = [index for index, frame in enumerate(frame_index) if frame % cfg.n_action_steps == 0]
        if not replans:
            raise RuntimeError("评估集里没有重规划点")

        total = 0.0
        count = 0.0
        with torch.inference_mode():
            for start in range(0, len(replans), args.batch_size):
                index = replans[start : start + args.batch_size]
                items = [dataset[i] for i in index]
                raw = {key: torch.stack([item[key] for item in items]) for key in keys}
                processed = pre(raw)
                if start == 0:
                    # 自检：真值 normalize→unnormalize 必须还原，否则 processor 不是来自 checkpoint
                    roundtrip = float((post(processed[ACTION].cpu()) - raw[ACTION]).abs().max())
                    if roundtrip > 1e-4:
                        raise RuntimeError(
                            f"归一化往返误差 {roundtrip:.2e}，processor 可能不是从 checkpoint 加载的"
                        )
                pred = policy.predict_action_chunk(processed)
                mask = (~processed["action_is_pad"]).unsqueeze(-1).float()
                total += float(((pred - processed[ACTION]).abs() * mask).sum())
                count += float(mask.sum())

        if count == 0:
            raise RuntimeError("没有有效样本（全被 action_is_pad 掩掉）")
        loss = total / count
        results.append({"checkpoint": ckpt, "loss": round(loss, 6)})
        print(f"  loss={loss:.4f}  重规划点={len(replans)}")

    return {
        "schema_version": 2,
        "kind": "offline",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "model": model_info,
        "dataset": {"root": str(root), "episodes": episodes},
        "results": results,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="ACT 离线评估")
    parser.add_argument("--config", required=True, help="评估配置（configs/eval/*.yaml）")
    parser.add_argument("--run", default=None, help="覆盖配置里的 run（train+eval 时由训练脚本注入）")
    parser.add_argument("--allow-train", action="store_true", help="允许评估集与训练集重叠")
    parser.add_argument("--device", default=None, help="覆盖 checkpoint 里的 device（如 cpu）")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--plan", action="store_true", help="只打印解析结果，不加载模型")
    args = parser.parse_args(argv)
    if args.batch_size <= 0:
        return _fail("--batch-size 必须是正整数", 2)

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
        out_dir = _make_output_dir(config["output_parent"], run.name)
    except ConfigError as exc:
        return _fail(f"[错误] {exc}", 3)

    print(f"[piper] 评估配置：{config_path}")
    print(f"[piper] run：{run}")
    print(f"[piper] 数据集：{config['dataset_root']}（{meta['episodes']} 集 / {meta['fps']:g} fps）")
    print(f"[piper] 评估集：{config['episodes']}")
    print(f"[piper] checkpoint：{config['checkpoint']}（{len(checkpoints)} 个）")
    print(f"[piper] manifest 校验：checked={manifest['checked']} 重叠={manifest['overlap']}")
    print(f"[piper] 输出目录：{out_dir}")

    if args.plan:
        print("[piper] 计划模式：不加载模型、不创建目录。")
        return 0

    try:
        payload = evaluate(config, checkpoints, args)
    except Exception as exc:  # noqa: BLE001 - 评估失败统一报一条，保留栈给调试
        import traceback

        traceback.print_exc()
        return _fail(f"[错误] 评估失败：{exc}", 1)

    payload["run"] = str(run)
    payload["manifest"] = manifest
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "offline_metrics.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"OFFLINE_METRICS={out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
