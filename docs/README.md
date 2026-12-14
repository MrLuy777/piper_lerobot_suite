# 文档导航

主入口已收敛为统一 CLI **`piper-suite <command>`**；架构设计见 [01_设计思路](architecture/01_设计思路.md) 与 [02_代码框架](architecture/02_代码框架.md)。

| 阶段 | 目标 | 出口判据 | 从哪开始 |
|---|---|---|---|
| [00_环境配置](00_环境配置/README.md) | 软件环境、机械臂上电、硬件信息、CAN 链路 | `piper-suite check can` 退出 0 | [01_软件环境](00_环境配置/01_软件环境.md) |
| [01_数据采集](01_数据采集/README.md) | probe → 构图 → 采集 → 校验归档 | `piper-suite check dataset` 退出 0 | [01_冒烟](01_数据采集/01_冒烟.md) |
| [02_模型训练](02_模型训练/README.md) | 数据集校验、分层切分、策略训练与离线多维评估 | `piper-suite eval-offline` 退出 0 | [01_训练烟测](02_模型训练/01_训练烟测.md) |
| [03_模型推理](03_模型推理/README.md) | 单从臂接入 → 回放 → 影子/闭环推理与评测 | `piper-suite check state` 退出 0 | [01_控制权前置](03_模型推理/01_控制权前置.md) |

## 最短路径

```bash
bash scripts/setup.sh && source scripts/activate.sh  # 00/01 一键安装（无卡加 --cpu，预览加 --preview）
piper-suite check env --strict-tools                 # 环境与工具链严格检查
piper-suite check config --machine configs/machine.toml
piper-suite check can
piper-suite check camera                             # 单从臂纯相机检查
piper-suite check probe                              # 主从只读 CAN + 双相机探针
piper-suite data record --task pickcube --layout-id layout-01 --goal-region center
piper-suite data promote <root>
```

## 脚本分工

| 入口 | 角色 | 说明 |
|---|---|---|
| `piper-suite` | 统一 Python CLI | 所有诊断、摆位、采集、训练、评估、回放、推理的唯一实现入口 |
| `scripts/setup.sh` | 一键安装脚本 | 按需 `apt` 安装系统工具链、同步 Python 3.11 `.venv` 并自检 |
| `scripts/activate.sh` | 环境入口（`source`） | 清空 `PYTHONPATH`、隔离外部 venv、前置 `.venv/bin` |
| `scripts/check/*.sh` / `scripts/run/*.sh` | 向后兼容薄转发 | 直接转发至 `piper-suite`，不在现场脚本中绑定 `pytest` |

## 离线回归用例归属

| 测试文件 | 覆盖范围 |
|---|---|
| `tests/test_00_env.py` | 软件环境、LeRobot 0.4.4、包来源与无 `wego-piper` 冲突 |
| `tests/test_suite_foundation.py` | `specs`、`errors`、两层配置 `config/`、CLI 骨架 |
| `tests/test_suite_hardware.py` | 纯数学 `safety`、`PiperConnection`、`OpenCVCamera`/抓帧卡死、`check`、`pose` |
| `tests/test_suite_adapter.py` | `PiperFollower`（含只读/闭环契约）与模型无关 `PolicyRunner`（ACT / Diffusion） |
| `tests/test_suite_data.py` | 标准 3 路采集、`piper_quality.json`、强制标注校验、原子合并与分层切分 |
| `tests/test_suite_pipeline.py` | `train`、`eval_offline` 缓存与多维指标、异步 `recorder`、`replay`、`infer` 失败归因 |
| `tests/test_suite_cli.py` | `piper-suite` 全子命令端到端 `--plan` / `--dry-run` / 退出码契约 |
| `tests/test_suite_scripts.py` | `scripts/` 薄转发脚本与回归边界契约 |

## 事实唯一出处

- 架构决策与 commit 规范：[01_设计思路](architecture/01_设计思路.md)
- 目录分层与模块契约：[02_代码框架](architecture/02_代码框架.md)
- CAN 帧表 / 比特率 / 控制器状态：[04_CAN链路](00_环境配置/04_CAN链路.md)
- 相机节点 / metadata 节点 / 路径漂移：[03_硬件信息](00_环境配置/03_硬件信息.md)
- 上电顺序 / 主从角色 / 接线：[02_组装与上电](00_环境配置/02_组装与上电.md)
- 单总线为什么不能软件写指令：[01_控制权前置](03_模型推理/01_控制权前置.md)
- 单从臂的链路 / 状态 / 姿态判据：[02_单从臂接入](03_模型推理/02_单从臂接入.md)
- 数据集 schema 与命名：[采集规范](01_数据采集/采集规范.md)
- 脚本参数 / 退出码 / 失败处理：[命令参考](命令参考/README.md)
