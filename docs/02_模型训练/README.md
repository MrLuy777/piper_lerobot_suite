# 02 模型训练

## 阶段目标

使用 LeRobot 原生训练管线与多维离线评估完成策略训练与筛选；统一入口为 `piper-suite train` / `piper-suite eval-offline`，配置模板见 [`configs/experiments/act_example.yaml`](../../configs/experiments/act_example.yaml)。

## 步骤

| # | 文档 | 状态 | 验收 |
|---|---|---|---|
| 1 | [01_训练烟测](01_训练烟测.md) | 已实现并可运行 | `piper-suite train-smoke <数据集根> --steps 20` / `scripts/run/train_smoke.sh` 退出 0 |
| 2 | [02_正式训练](02_正式训练.md) | 管线与离线回归已验证 | `piper-suite train` 退出 0，产出 `resolved_config.yaml` 与 `train_manifest.json` |
| 3 | [03_离线评估](03_离线评估.md) | 已实现 | `piper-suite eval-offline` 退出 0，产出 `offline_metrics.json` |
| 4 | [04_VLA状态过拟合排查与整改](04_VLA状态过拟合排查与整改.md) | 已整理落盘 | 覆盖根因定位、4 项定量判据与数据/YAML/LoRA 整改方法 |

## 阶段出口判据

`piper-suite train --config <cfg.yaml> --plan` 校验通过；正式训练退出码 0 并生成 `train_manifest.json`。

## 失败时先查什么

- `dataset_root` 指错 → 先用 `piper-suite check dataset <root>` 核验；
- 旧 8 路数据集 → 缺少/不符标准 3 路契约，见 [采集规范](../01_数据采集/采集规范.md)；
- 缺视频后端或混合精度不兼容 → 设置 `experiment.precision: auto`（或 `fp32` / `fp16`）；
- OOM → 降 `experiment.batch_size` 或加 `--batch-size 4` 覆盖。
