# piper-tasks

Piper 主从机械臂 × [LeRobot](https://github.com/huggingface/lerobot) 的开源适配仓。
目标是把「采数据 → 训策略 → 实机验证」这条链路里**与硬件打交道的部分**固定下来：
可复现的环境、只读采集器、数据规范、实机测试骨架，其余交给 LeRobot 生态。

## 定位

| 本仓负责 | 依赖上游 | 不重复实现 |
| --- | --- | --- |
| 单 CAN 主从只读采集、数据集规范、实机运行骨架、可复现环境 | `lerobot`（策略/训练/数据集）、`lerobot-robot-wego-piper`（设备插件）、`piper-sdk`（CAN 协议） | 策略网络、LeRobot 数据集格式、机械臂固件行为 |

判断一个改动该不该进本仓，用这条线：**它是否与“这台机器上怎么把数据变成可复现的实验”有关**。
是，就进；只是策略结构或训练技巧，交给上游。

## 能力矩阵

| 能力 | 状态 | 入口 |
| --- | --- | --- |
| 只读数据采集（主臂目标 + 从臂反馈 + 双相机） | ✅ 可用 | [`scripts/20_record.sh`](scripts/20_record.sh) |
| 数据集完整性校验 | ✅ 可用 | [`scripts/30_verify.sh`](scripts/30_verify.sh) |
| 无硬件环境自检 / CI | ✅ 可用 | [`scripts/check_env.sh`](scripts/check_env.sh)、`scripts/test.sh` |
| 训练链路验证（ACT smoke） | 🧪 冒烟 | [`scripts/40_train_smoke.sh`](scripts/40_train_smoke.sh) |
| 实机推理 / 回放（边测） | ⏳ 规划中 | 见 [路线图](docs/06_路线图与扩展点.md) |
| 双 CAN 上的 LeRobot 原生 `teleoperate`/`record` | ⏳ 待硬件验证 | 需要第二块 CAN 适配器 |

状态标记：✅ 已验证可用 · 🧪 只能验证管线 · ⏳ 尚未实现或未验证。

## 数据流

```
主臂 leader ──0x155/0x156/0x157/0x159──┐
                                      ├─ CAN ──> piper_collect ──> LeRobot 数据集 ──> lerobot-train
从臂 follower ──0x2A1…0x2A8 反馈──────┘         (只读)              (v3.0 schema)        (ACT 等)
                                                                        │
                                                        实机推理 / 回放（规划中）
```

关键事实：主臂只在被带动时才发控制帧，所以 `action` 是「主臂已经发出的目标」，
而 `observation.state` 是「从臂实际反馈」。这也是本仓坚持**只读**采集的原因——
软件若同时往同一组控制 ID 写指令，会和主臂抢控制权。

## 使用路径

用法以仓库文档为准，按目标选入口：

| 你的目标 | 读这个 |
| --- | --- |
| 第一次装环境、跑无硬件自检 | [`docs/00_快速开始.md`](docs/00_快速开始.md) |
| 真正 probe / 采集 / 校验（**操作主文档**） | [`docs/02_操作指南.md`](docs/02_操作指南.md) |
| 硬件事实与取证方法（CAN / 相机 / 主从） | [`docs/01_硬件与CAN.md`](docs/01_硬件与CAN.md) |
| 采集规范、字段语义、命名 | [`docs/03_采集规范.md`](docs/03_采集规范.md) |
| 训练、推理与实机测试 | [`docs/04_训练_推理与实机测试.md`](docs/04_训练_推理与实机测试.md) |
| 数据集在哪、能否训练 | [`docs/05_数据清单.md`](docs/05_数据清单.md) |
| 想扩展本仓（新任务/新策略/新硬件） | [`docs/06_路线图与扩展点.md`](docs/06_路线图与扩展点.md) |

最短路径：`docs/00` 的三条命令 → `docs/02` 的 `00 → 10 → 20 → 30`。

## 快速开始

```bash
source scripts/activate.sh   # 进入项目环境：清空 PYTHONPATH、取消外部 venv、隔离 pytest 插件
uv sync
scripts/test.sh
uv run piper-collect --help
```

`scripts/activate.sh` 是本仓唯一的“环境入口”。装了 ROS 或同时开着别的 venv 的机器，
不 source 它就容易出现“插件被误加载 / 解释器用错”的问题；`scripts/check_env.sh`
会把这一步列为单独一项检查。

`uv sync` 按 `.python-version` 使用 Python 3.11，安装 `lerobot==0.4.4`、
`lerobot-robot-wego-piper==0.3.1`、`piper-sdk==0.7.0a1`，并以 editable 方式安装本仓
（`src/` 布局，包名 `piper-tasks`）。三条命令都不需要 CAN 与相机。

`scripts/test.sh` 的默认口径是 `37 collected / 2 deselected / 35 selected`：带 `hardware`
marker 的 2 个真机冒烟用例被 `-m "not hardware"` 过滤掉，所以显示 deselected；显式
`scripts/test.sh -m hardware` 去跑它们时，缺少 `configs/cameras.toml` 或
`configs/local.env` 才会 skip。CI 固定跑默认命令。

每个用例断言什么、失败说明什么，见
[快速开始 · 测试与验证](docs/00_快速开始.md#测试与验证)（测试文件里每个用例的 docstring 同义）。

## 设计约定

1. **只读优先**。采集器用 `ConnectPort(piper_init=False)`，不使能、不回零、不切模式、
   不改主从角色。要做软件遥操作，先读 [硬件与 CAN](docs/01_硬件与CAN.md) 里「控制权」那节。
2. **事实与配置分离**。设备路径、CAN 名属于本机事实，放 `configs/*.toml`、`configs/local.env`
   （均被 git 忽略）；仓内只保留 `*.example`，并写明取证方法。
3. **上游零拷贝**。`lerobot`、`piper-sdk`、插件只钉版本（见 `uv.lock`、[`ext/SOURCES.md`](ext/SOURCES.md)）；
   自有采集器以 vendored 形式放在 `src/`，版本与改动记录在 [`VENDOR.md`](VENDOR.md)。

## 扩展点

新增能力时，尽量落在已有接口上，而不是另起一套：

| 想加什么 | 落点 |
| --- | --- |
| 新任务 / 新目标区域 | [`configs/tasks.yaml`](configs/tasks.yaml) |
| 新策略 / 训练参数 | [`scripts/40_train_smoke.sh`](scripts/40_train_smoke.sh) + [训练文档](docs/04_训练_推理与实机测试.md) |
| 实机推理 / 回放 | 新增 `scripts/50_*.sh`，复用只读采集通道；见 [路线图](docs/06_路线图与扩展点.md) |
| 新硬件变体（双 CAN / 换相机） | `configs/cameras.example.toml` + [硬件取证](docs/01_硬件与CAN.md) |
| 新数据字段 / schema | [`src/piper_collect/dataset.py`](src/piper_collect/dataset.py) + [`tests/test_01_schema.py`](tests/test_01_schema.py) |
| 升级 vendored 代码 | [`scripts/sync_upstream.sh`](scripts/sync_upstream.sh) + [`VENDOR.md`](VENDOR.md) |

## 路线图

| 阶段 | 主题 |
| --- | --- |
| 0.1（当前） | 采集链路稳定、文档自洽、CI 可复现 |
| 0.2 | 双 CAN 原生链路验证、实机回放与推理骨架、评测协议 |
| 0.3+ | 多任务/多硬件变体、边缘设备部署、数据版本管理 |

详细拆解与验收标准见 [`docs/06_路线图与扩展点.md`](docs/06_路线图与扩展点.md)。

## 目录导读

| 路径 | 说明 |
| --- | --- |
| `src/piper_collect/` | vendored 采集器：只读采样、双相机、数据集写入与校验 |
| `scripts/` | 入口脚本：`00_setup` → `10_probe` → `20_record` → `30_verify` → `40_train_smoke`；辅助：`env.sh`、`check_env.sh`、`test.sh`、`sync_upstream.sh` |
| `tests/` | 无硬件回归 + `hardware` 冒烟测试 |
| `configs/` | 相机与本机配置的示例（真实配置不入库）、`tasks.yaml` |
| `docs/` | 快速开始、硬件取证、操作、采集规范、训练推理、数据清单、路线图 |
| `captures/` | 采集暂存区（git 忽略，仅保留占位） |
| `ext/` | 外源依赖记录（`SOURCES.md`），内容不入库 |
| `VENDOR.md` / `NOTICE` / `LICENSE` | vendored 对账与许可信息 |

## 参与贡献

- 改文档：直接提 PR；文档里的命令默认可以照抄执行，若不能，是文档 bug。
- 改脚本：保持 `--help` 与实际行为一致，并同步 `docs/02` 的参数速查表。
- 改采集器：先看 [`VENDOR.md`](VENDOR.md) 的“如何同步上游”，避免产生第二份实现。
- 硬件差异：在 [硬件与 CAN](docs/01_硬件与CAN.md) 里补“取证命令 + 实测值”，不要改写成普适结论。

## 许可与来源

本仓以 **Apache-2.0** 分发，见 [`LICENSE`](LICENSE)、[`NOTICE`](NOTICE)。
vendored 的 `piper_collect` 来源与改动见 [`VENDOR.md`](VENDOR.md)。
