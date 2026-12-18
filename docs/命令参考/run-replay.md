# `piper-suite replay`（`scripts/run/replay.sh`）

将已采集数据集指定 episode 的动作轨迹按目标帧率下发至真机从臂执行回放，并记录逐帧跟踪误差 `metrics.json`。

## 用法

```bash
piper-suite replay --dataset <数据集根> [--episode 0] [--dry-run] [--yes]
scripts/run/replay.sh --dataset <数据集根> [--episode 0] [--fps 30] [--record]
```

## 安全门控与常用选项

- 非 `--dry-run` 模式真机回放前必须交互输入 `REPLAY` 二次确认（或显式传 `--yes`）；
- 起播前先校验当前从臂姿态与第 0 帧动作偏差，超过 `--max-start-delta`（默认 `15.0°`）立即拒绝启动；
- 真机执行全程受安全包络、步幅/速率限幅与异常收敛状态机保护。

| 选项 | 说明 | 默认值 |
|---|---|---|
| `--dataset <路径>` | 标准 3 路数据集根目录 | 必填 |
| `--episode <N>` | 回放的 episode 索引 | `0` |
| `--fps <值>` | 覆盖数据集 `meta/info.json` 帧率 | 数据集值 |
| `--speed-mode auto\|fixed` / `--speed <0-100>` | CAN 速度模式与最高/固定百分比 | `auto` / `80` |
| `--joint-step-rad <rad>` / `--gripper-interval <s>` | 单步关节限幅与夹爪最小发送间隔 | `0.08` / `0.1` |
| `--max-start-delta <度>` | 起播最大关节角偏差阈值 | `15.0` |
| `--record` | 同步异步录制轨迹日志与双路并排视频 | 关闭 |
| `--run-dir <路径>` / `--captures-dir <路径>` | 回放日志输出目录 | `captures/replay_*` |
| `--dry-run` | 仅检查起播条件与参数，不连接执行 | 关闭 |
| `--yes` | 跳过 `REPLAY` 交互确认（仅脚本化确认后使用） | 关闭 |

## 退出码

- `0`：回放完成或 `--dry-run` 检查通过
- `3`：起播姿态偏差过大或数据集参数无效
- `1`：未输入 `REPLAY` 取消或真机执行异常
