# piper-suite

AgileX Piper（7-DoF：6 关节 + 夹爪）× [LeRobot](https://github.com/huggingface/lerobot) 的全链路实验套件。
覆盖「硬件检查 → 只读数据采集 → 校验/合并/分层切分 → 多策略训练 → 离线多维评估 → 轨迹回放与实机推理评测」完整闭环。

## 定位

| 本仓负责 | 依赖上游 | 不重复实现 |
| --- | --- | --- |
| 硬件抽象与安全护栏、标准 3 路只读采集、数据集校验/合并/切分、训练编排、离线评测、回放与实机推理 | `lerobot`（数据集 / 策略工厂 / 训练管线）、`piper-sdk`（CAN 协议） | 策略网络结构、LeRobot 数据集底层格式、机械臂固件插补 |

## 能力矩阵

| 能力 | 状态 | 入口 |
| --- | --- | --- |
| 无硬件环境自检 / CI（含工具链与隔离检查） | ✅ 可用 | `piper-suite check env` |
| 硬件配置与单从臂纯相机 / CAN / 状态检查 | ✅ 可用 | `piper-suite check config\|can\|camera\|state\|probe` |
| 只读数据采集（标准 3 路特征 + `meta/piper_quality.json`） | ✅ 可用 | `piper-suite data record` |
| 数据集校验、归档、原子合并与分层留出切分 | ✅ 可用 | `piper-suite check dataset` / `piper-suite data promote\|merge\|split` |
| 姿态安全摆位（查看 / 单次低速步进 / 失能 / 保持） | ✅ 可用 | `piper-suite pose show\|goto\|release\|hold` |
| 策略训练与烟测（多策略切换 + 可配置精度 + `train_manifest`） | ✅ 可用 | `piper-suite train` / `train-smoke` |
| 离线多维评估（复用数据集 + 分关节/步曲线/平滑度） | ✅ 可用 | `piper-suite eval-offline` |
| 开环轨迹回放与跟踪误差统计 | ✅ 可用 | `piper-suite replay` |
| 实机影子 / 闭环推理（异步录像 + 6 类失败归因） | ✅ 可用 | `piper-suite infer` |

## 快速开始

一键安装（按需安装 `iproute2` / `can-utils` / `v4l-utils` / `ffmpeg`、同步 Python 3.11 `.venv` 并自检）：

```bash
bash scripts/setup.sh        # 可选：--preview / --no-apt / --dry-run
source scripts/activate.sh   # 进入当前 shell 环境
```

或分步执行：

```bash
source scripts/activate.sh   # 清空 PYTHONPATH、隔离外部 venv 并前置 .venv/bin
uv sync                      # 按 uv.lock 安装 Python 3.11 依赖（含 PyTorch CUDA 12.9）
piper-suite check env
piper-suite --help
```

配置模板（真实本机配置不被 git 跟踪）：
- 本机硬件 Profile：`cp configs/machine.example.toml configs/machine.toml`
- 实验配置模板：见 [configs/experiments/](configs/experiments)

## 架构与文档

- 设计思路与架构决策：[01_设计思路](docs/architecture/01_设计思路.md)
- 代码框架与模块契约：[02_代码框架](docs/architecture/02_代码框架.md)
- 文档导航：[docs/README.md](docs/README.md)
- 整改待办：[docs/整改待办.md](docs/整改待办.md)

## 目录导读

| 路径 | 说明 |
| --- | --- |
| `src/piper_suite/` | 统一核心包：`specs`、`errors`、`config`、`hardware`、`adapter`、`data`、`pipeline`、`cli` |
| `configs/` | `machine.example.toml` 与 `experiments/` 实验模板 |
| `scripts/` | `activate.sh` 及转发至 `piper-suite` 的极薄兼容入口 |
| `tests/` | 纯离线单元测试与仿真回归（`MockArm` / `MockRobot` / `MockCamera`） |
| `docs/` | 架构文档、操作指南与命令参考 |

## 许可与来源

本仓以 **Apache-2.0** 分发，见 [`LICENSE`](LICENSE)、[`NOTICE`](NOTICE)。
