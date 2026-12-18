# `piper-suite train`（`scripts/run/train_act.sh` / `scripts/run/train_smolvla.sh`）

校验数据集 → 计算分层切分 → 按设备能力解析混合精度 → 调用 `lerobot-train` → 生成不可变 `train_manifest.json`。

## 用法

```bash
piper-suite train --config configs/experiments/act_example.yaml \
  [--dataset-root <数据集根>] [--output-parent <运行父目录>] \
  [--train-task-name <运行名>] [--steps N] [--batch-size N] \
  [--precision auto|bf16|fp16|fp32] [--eval-config <eval.yaml>] [--plan]
```

- 微调 SmolVLA 可传入 `configs/experiments/smolvla_example.yaml`（支持 `policy.path` 本地预训练权重与 `rename_map` 双相机映射）；
- `--train-task-name`（兼容别名 `--task-name`）仅决定输出目录与 `repo_id`，不影响数据集内写入模型的自然语言 `task` 字段；
- 若实验开启 `trackio.enable: true`，可通过 `env -u ALL_PROXY -u all_proxy .venv/bin/trackio show --project lerobot` 启动本地看板查看 Loss 曲线（详见 [02_正式训练](../02_模型训练/02_正式训练.md#查看-loss-曲线trackio)）。

## 退出码

- `0`：成功
- `2`：参数错误或配置文件不可读
- `3`：配置 Schema、切分规则或数据集校验不合法
- `1`：`lerobot-train` 运行失败（manifest 仍保留以记录失败原因）
