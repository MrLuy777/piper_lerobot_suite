# `piper-suite eval-offline`（`scripts/run/eval_offline.sh`）

模型无关的离线开环误差评估，复用 `LeRobotDataset` 并在 `offline_metrics.json` 输出标量 loss、分关节 L1、chunk 步曲线与动作平滑度。

## 用法

```bash
piper-suite eval-offline --config configs/experiments/eval_example.yaml \
  [--run <训练运行目录>] [--device auto|cpu|cuda] \
  [--batch-size 16] [--allow-train] [--plan]
```

## 退出码

- `0`：成功
- `2`：参数错误或配置文件不可读
- `3`：配置不合法或评估集与训练集发生重叠（未传 `--allow-train`）
- `1`：模型加载或评估执行失败
