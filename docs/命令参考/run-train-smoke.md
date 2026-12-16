# `piper-suite train-smoke`（`scripts/run/train_smoke.sh`）

训练烟测。脚本：[scripts/run/train_smoke.sh](../../scripts/run/train_smoke.sh)

## 用途

免 YAML 直接在指定数据集上用 `lerobot-train` 跑一次极短 ACT（默认 20 步、CPU、batch size 2），只验证“数据能被读取、模型能前进一步、loss/日志能落盘”。不代表策略有效，也不能用来评价抓取成功率。

## 用法

```bash
piper-suite train-smoke captures/20261210_1530_pickcube [--steps 20] [--device cpu] [--plan]
scripts/run/train_smoke.sh captures/20261210_1530_pickcube --steps 5 --device cpu
```

## 选项

| 选项 | 说明 |
|---|---|
| `<数据集根>` | 必填；通过 `piper-suite check dataset` 的标准 3 路数据集目录 |
| `--steps <N>` | smoke 步数，默认 `20` |
| `--device <设备>` | 训练设备（`auto` / `cpu` / `cuda`），默认 `cpu`；没有 CUDA 时不要传 `cuda` |
| `--batch-size <N>` | batch size，默认 `2` |
| `--repo-id <id>` | 数据集 repo id，默认 `local/smoke_<数据集目录名>`，只用于本地读取 |
| `--output-dir <目录>` | 输出目录，默认 `<output-parent>/train_smoke_<YYYYmmdd_HHMMSS>` |
| `--output-parent <目录>` | 默认输出父目录，默认 `runs` |
| `--captures-dir <目录>` | 兼容旧参数别名，如传入则覆盖 `--output-parent` |
| `--plan` | 仅校验数据集并打印将要执行的 `lerobot-train` 命令，不实际启动训练 |
| `-h, --help` | 显示帮助并退出 |

## 内部命令

```bash
lerobot-train \
  --dataset.repo_id=<repo-id> --dataset.root=<数据集根> --dataset.use_imagenet_stats=false \
  --policy.type=act --policy.device=<设备> --policy.repo_id=local/smoke \
  --policy.push_to_hub=false --output_dir=<输出目录>/train_out \
  --steps=<N> --batch_size=<batch-size> --num_workers=0 \
  --save_checkpoint=false --trackio.enable=false
```

执行后会在 `<输出目录>` 下写入 `train.log`（同步输出到终端）和 `smoke_manifest.json`（不保存模型权重）。注意：训练命令没有 `--dataset.push_to_hub` 参数，CLI 不会传。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | smoke 或 `--plan` 完成 |
| 2 | 参数解析错误 |
| 3 | 数据集不合法、缺失 `meta/info.json` 或 `--steps`/`--batch-size` 非正数 |
| 1 | `lerobot-train` 子进程返回非 0 退出码 |

## 示例

```bash
scripts/check/dataset.sh captures/20261210_1530_pickcube --expect-episodes 3
scripts/run/train_smoke.sh captures/20261210_1530_pickcube --steps 5
```

## 失败处理

- `未找到 lerobot-train` → 仓库根 `uv sync`；
- 数据集读入失败 → 先用 [check-dataset](check-dataset.md) 校验同一个 root；
- 显存/内存不足 → 保持 `--device cpu` 并降低 `--steps` 或 `--batch-size`。

## 所属步骤

[02_模型训练/01_训练烟测](../02_模型训练/01_训练烟测.md)
