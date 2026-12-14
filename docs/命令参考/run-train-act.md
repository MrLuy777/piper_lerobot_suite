# `piper-suite train`（`scripts/run/train_act.sh`）

校验数据集 → 计算分层切分 → 按设备能力解析混合精度 → 调用 `lerobot-train` → 生成不可变 `train_manifest.json`。

## 用法

```bash
piper-suite train --config configs/experiments/act_example.yaml \
  [--dataset-root <数据集根>] [--output-parent <运行父目录>] \
  [--task-name <任务名>] [--steps N] [--batch-size N] \
  [--precision auto|bf16|fp16|fp32] [--eval-config <eval.yaml>] [--plan]
```

## 退出码

- `0`：成功
- `2`：参数错误或配置文件不可读
- `3`：配置 Schema、切分规则或数据集校验不合法
- `1`：`lerobot-train` 运行失败（manifest 仍保留以记录失败原因）
