# `piper-suite infer`（`scripts/run/infer.sh`）

单从臂影子与闭环实机推理，复用 `PiperFollower` 安全护栏与 `PolicyRunner`，支持后台异步录像及 6 类失败模式评测落盘。

## 用法

```bash
piper-suite infer --checkpoint <.../pretrained_model> \
  [--machine configs/machine.toml] [--dataset <数据集根>] \
  [--execute] [--fps <默认继承训练集>] [--seconds 20] [--episodes 1] \
  [--n-action-steps N] [--temporal-ensemble-coeff 0.01] \
  [--device auto|cpu|cuda] [--task "<自然语言指令>"] \
  [--speed-mode auto|fixed] [--speed 80] [--joint-step-rad 0.08] \
  [--gripper-interval 0.1] [--no-gripper] \
  [--record] [--layout <id>] [--operator <name>] \
  [--label success|fail] [--failure-mode <类别>] [--no-label] \
  [--plan] [--yes]
```

- 默认影子模式保持只读；加 `--execute` 才使能机械臂并下发指令（需确认 `ROLLOUT` 或加 `--yes`）；
- 未传 `--fps` 时自动从数据集 `meta/info.json` 读取真实采集 `fps`；
- 对 SmolVLA 等语言条件策略，未传 `--task` 时会从单任务数据集自动推导 `task`；多任务数据集须通过 `--task` 显式指定目标指令；
- 产物包含逐帧 `infer.jsonl`、会话摘要 `infer_summary.json`、评测统计 `metrics.json`（6 类失败模式：`不动`、`抖动`、`抓空`、`越界`、`中途停`、`未完成`）与可选拼帧 MP4。

## 退出码

- `0`：运行完成且无异常保护停机
- `1`：状态超时、相机卡死/偏斜、连续限幅熔断或推理超时
- `2`：参数或用法错误
- `3`：checkpoint 契约（非标准 3 路特征）或数据集包络不合法
- `130`：用户 `Ctrl-C` 中断（停发并保持当前位姿）
