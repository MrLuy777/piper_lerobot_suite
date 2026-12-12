# 文档导航

四个阶段，按顺序做。每个阶段一个文件夹，文件夹内按 **step** 走。每篇 step 只有五节：
`目的`、`## 操作`、`## 验收`、`## 失败时先查什么`、`## 对应脚本`。

脚本的参数、退出码与失败处理统一在 [命令参考](命令参考/README.md)；step 文档只链接，不复制。

| 阶段 | 目标 | 出口判据 | 从哪开始 |
|---|---|---|---|
| [00_环境配置](00_环境配置/README.md) | 软件环境、机械臂上电、硬件信息、CAN 链路 | `scripts/check/can.sh` 退出 0 | [01_软件环境](00_环境配置/01_软件环境.md) |
| [01_数据采集](01_数据采集/README.md) | probe → 构图 → 采集 → 校验归档 | `scripts/check/dataset.sh` 退出 0 | [01_冒烟](01_数据采集/01_冒烟.md) |
| [02_模型训练](02_模型训练/README.md) | 数据集能被 loader 读入、训练循环能前进 | `scripts/run/train_smoke.sh` 退出 0 | [01_训练烟测](02_模型训练/01_训练烟测.md) |
| [03_模型推理](03_模型推理/README.md) | 单从臂接入 → 回放 / 推理 / 评测 | 待定（接入判据：`scripts/check/state.sh` 退出 0） | [01_控制权前置](03_模型推理/01_控制权前置.md) |

## 最短路径

```bash
source scripts/activate.sh && uv sync      # 00/01 软件环境
scripts/check/env.sh                  #   验收
scripts/check/devices.sh                   # 00/02 组装与上电（人工确认 4 项）
scripts/check/config.sh                    # 00/03 硬件信息（先填 configs/）
scripts/check/can.sh                       # 00/04 CAN 链路
scripts/check/probe.sh                     # 01/01 冒烟
scripts/run/record.sh          # 批次参数先写进 configs/local.env
scripts/run/promote.sh <root> --expect-episodes 3   # 01/04 校验 + 归档
```

## 脚本分工

| 目录 | 角色 | 是否只读 |
|---|---|---|
| `scripts/check/` | 验收：给出可判定的通过/失败 | 是（不改 CAN、不写数据集） |
| `scripts/run/` | 运行：产生动作或数据 | 否（采集/训练） |
| `scripts/tools/` | 维护：vendored 同步等 | 默认只读，`--apply` 才写 |
| `scripts/activate.sh`、`scripts/lib.sh` | 入口与公共库（`source` 用） | — |
| `docs/命令参考/` | 每个脚本的参数、退出码、失败处理 | — |

## 用例归属

| 测试文件 | 条数 | 归属 |
|---|---|---|
| `tests/test_00_env.py` | 6 | 00/01 软件环境 |
| `tests/test_03_config.py` | 4 | 00/03 硬件信息 |
| `tests/test_02_offline_pipeline.py` | 5 | 01/01 冒烟 |
| `tests/test_04_probe_contract.py` | 3 | 01/01 冒烟 |
| `tests/test_piper_collect.py` | 17 | 01/03 正式采集 |
| `tests/test_sampling_timing.py` | 4 | 01/03 正式采集 |
| `tests/test_01_schema.py` | 3 | 01/04 校验与归档 |
| `tests/test_05_verify_contract.py` | 3 | 01/04 校验与归档 |
| `tests/test_07_config_reader.py` | 4 | 公共库：`configs/` 读取 |
| `tests/test_08_merge_meta.py` | 5 | 01/04 校验与归档（合并元数据） |
| `tests/test_09_train_config.py` | 7 | 02/02 正式训练（holdout 与训练集推导） |
| `tests/test_10_eval_config.py` | 17 | 02/03 离线评估（配置与冲突校验） |
| `tests/test_12_infer.py` | 25 | 03/04 实机推理（包络与限幅、观测构造、动作统计、取帧顺序、入口参数透传、影子首块窗口） |

## 事实唯一出处

- CAN 帧表 / 比特率 / 控制器状态：只写在 [04_CAN链路](00_环境配置/04_CAN链路.md)。
- 相机节点 / metadata 节点 / 路径漂移：只写在 [03_硬件信息](00_环境配置/03_硬件信息.md)。
- 上电顺序 / 主从角色 / 接线：只写在 [02_组装与上电](00_环境配置/02_组装与上电.md)。
- 单总线为什么不能软件写指令：只写在 [01_控制权前置](03_模型推理/01_控制权前置.md)。
- 单从臂的链路 / 状态 / 姿态判据：只写在 [02_单从臂接入](03_模型推理/02_单从臂接入.md)。
- 数据集 schema 与命名：只写在 [采集规范](01_数据采集/采集规范.md)。
- 脚本参数 / 退出码 / 失败处理：只写在 [命令参考](命令参考/README.md)。
- ACT 官方评测口径与本仓的差距：只写在 [02/03 离线评估](02_模型训练/03_离线评估.md)。

其他文档涉及这些内容时只链接，不复制。
