# 02 模型训练

## 阶段目标

确认数据集能被现版 loader 读入、训练循环能前进；正式训练走 `run/train_act.sh`，
按 `--config` 指定的训练配置（模板 [`configs/train/act_example.yaml`](../../configs/train/act_example.yaml)），产物自带 manifest 与净化配置。

## 步骤

| # | 文档 | 状态 | 验收 |
|---|---|---|---|
| 1 | [01_训练烟测](01_训练烟测.md) | 已验证（CPU 20 步） | `scripts/run/train_smoke.sh` 退出 0、loss 有限 |
| 2 | [02_正式训练](02_正式训练.md) | 待实测 | `run/train_act.sh` 退出 0，产出 manifest |
| 3 | [03_离线评估](03_离线评估.md) | v1 已实现 | `run/eval_offline.sh` 退出 0，`norm_roundtrip_max` ≤ 1e-5 |

## 阶段出口判据

`scripts/run/train_smoke.sh <root>` 退出码 0，且输出目录在 `captures/train_smoke_*` 下。

## 失败时先查什么

- `--dataset.root` 指错 → 用 `scripts/check/dataset.sh` 确认过的 root；
- 旧 schema → 列名/维度不匹配，见 [采集规范](../01_数据采集/采集规范.md)；
- 缺视频后端 → 检查环境里的 ffmpeg/torch；
- OOM → 保持 `--device cpu`、降低 `--steps`。
