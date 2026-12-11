# run/train_smoke.sh

训练烟测。脚本：[scripts/run/train_smoke.sh](../../scripts/run/train_smoke.sh)

## 用途

用 `lerobot-train` 在 CPU 上跑一次极短 ACT（默认 20 步），只验证“数据能被读取、模型能前进一步、
loss/日志能落盘”。不代表策略有效，也不能用来评价抓取成功率。

## 用法

```bash
scripts/run/train_smoke.sh captures/20261210_1530_pickcube_s1
scripts/run/train_smoke.sh captures/20261210_1530_pickcube_s1 --steps 5 --device cpu
```

## 选项

| 选项 | 说明 |
|---|---|
| `<数据集根>` | 必填；通常是通过 `check/dataset.sh` 的那个 root；相对路径按仓库根解析 |
| `--steps <N>` | smoke 步数，默认 20 |
| `--device <设备>` | 训练设备，默认 `cpu`；没有 CUDA 时不要改成 `cuda` |
| `--repo-id <id>` | 数据集 repo id，默认 `local/smoke_<数据集目录名>`，只用于本地读取 |
| `--output-dir <目录>` | 输出目录，默认 `<PIPER_CAPTURES_DIR>/train_smoke_<YYYYmmdd_HHMMSS>` |
| `-h, --help` | 显示帮助并退出 |

## 内部命令

```bash
uv run --no-sync lerobot-train \
  --dataset.repo_id=<repo-id> --dataset.root=<数据集根> \
  --policy.type=act --policy.device=<设备> --policy.repo_id=local/smoke \
  --policy.push_to_hub=false --output_dir=<输出目录> \
  --steps=<N> --batch_size=2 --num_workers=0 \
  --save_checkpoint=false --wandb.enable=false
```

注意：训练命令没有 `--dataset.push_to_hub` 参数，本脚本不会传。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | smoke 完成 |
| 1 | 参数/路径/依赖问题（启动前拒绝） |
| 其它 | `lerobot-train` 的原始退出码 |

## 示例

```bash
scripts/check/dataset.sh captures/20261210_1530_pickcube_s1 --expect-episodes 3
scripts/run/train_smoke.sh captures/20261210_1530_pickcube_s1 --steps 5
```

## 失败处理

- `未找到 lerobot-train` → 仓库根 `uv sync`；
- 数据集读入失败 → 先用 [check-dataset](check-dataset.md) 校验同一个 root；
- 显存/内存不足 → 保持 `--device cpu` 并降低 `--steps`（`batch_size=2` 固定）。

## 所属步骤

[02_模型训练/01_训练烟测](../02_模型训练/01_训练烟测.md)
