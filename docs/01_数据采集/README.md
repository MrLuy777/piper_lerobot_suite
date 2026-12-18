# 01 数据采集

## 阶段目标

在真实硬件上采到一份“能被校验、能被训练读入”的 LeRobot v3.0 数据集。

## 步骤

| # | 文档 | 验收 | 通过判据 |
|---|---|---|---|
| 1 | [01_冒烟](01_冒烟.md) | `scripts/check/probe.sh` | `valid: true`、四路 Hz>0、两路 `[480,640,3]`、从臂 age≤0.2 |
| 2 | [02_构图检查](02_构图检查.md) | `piper-suite data record --config ...` | 两侧 640×480 不黑不冻结、构图正确；`s` 存下样片 |
| 3 | [03_正式采集](03_正式采集.md) | `scripts/run/record.sh --config ...` | 退出码 0；`episodes × episode_seconds × fps` 帧 |
| 4 | [04_校验与归档](04_校验与归档.md) | `scripts/run/promote.sh` | 校验退出 0 且归档到 `machine.data_dir` |

阶段出口：`piper-suite check dataset` 通过，并用 `piper-suite data promote` 归档到 `configs/machine.toml` 配置的 `data_dir`。

## 可选：固定相机位姿校准与多数据集合并

- [05_固定相机位姿校准](05_固定相机位姿校准.md)：生成/打印/粘贴 ArUco 标签，登记基准并检测外部相机是否被晃动（`piper-suite camera register-ref` / `check-ref`）。
- [06_多数据集合并](06_多数据集合并.md)：`data merge --plan` 预检、多路径/通配符原子合并与合并后验收。

## 规范与清单

- [采集规范](采集规范.md)：目录命名、每集流程、字段语义、`goal_region` 规则、不变量。
- [数据集清单](数据集清单.md)：本机已有数据集、schema 代、能否训练。

## 失败时先查什么

- 四路没有数 → 回 [00_环境配置/04_CAN链路](../00_环境配置/04_CAN链路.md) 复查 `check/can.sh`；
- 相机打不开 → [00_环境配置/03_硬件信息](../00_环境配置/03_硬件信息.md)，并用 `fuser -v` 查占用；
- `action` 流 0 Hz → 主臂静止不发帧，probe/每集开始都要带动主臂和夹爪；
- 校验不通过 → [04_校验与归档](04_校验与归档.md) 的“失败时先查什么”。
