# check/env.sh

软件环境自检。脚本：[scripts/check/env.sh](../../scripts/check/env.sh)

## 用途

不接触硬件，逐项检查解释器、依赖版本、插件注册、vendored 包来源与 CLI 入口，
每项打印 `PASS`/`FAIL`，最后汇总。

## 用法

```bash
scripts/check/env.sh
scripts/check/env.sh --help
```

## 选项

| 选项 | 说明 |
|---|---|
| `-h, --help` | 显示帮助并退出 |

## 检查项

| # | 检查 | 失败含义 |
|---|---|---|
| 1 | `PYTHONPATH` 为空 | 未 source `activate.sh`，或 shell 里有 ROS 环境 |
| 2 | 未激活外部 venv | 当前 shell 属于别的项目 |
| 3 | `uv` 在 `PATH` | 未安装 uv |
| 4 | `.venv` 存在且含 `bin/python` | 未 `uv sync` 或环境不完整 |
| 5 | Python 3.11.x | 解释器版本不对 |
| 6 | `lerobot==0.4.4` | 依赖漂移，检查 `uv.lock` |
| 7 | `MotorsBusBase` 存在 | lerobot 版本不是 0.4.4 |
| 8 | `piper_follower` 已注册 | 插件未安装或版本不对 |
| 9 | `piper_collect` 来自本仓 `src/` | 同名包被遮蔽（另一个 venv / 全局 site-packages） |
| 10 | `piper-collect` 与 `piper-check` 可执行 | 入口缺失或环境不完整 |
| 11 | `tests/test_00_env.py` 通过 | 环境层用例失败，按 pytest 输出修 |

全部通过时共 12 行 `PASS`（第 10 项含两个 CLI）。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 全部 PASS |
| 1 | 至少一项 FAIL |

## 示例

```bash
source scripts/activate.sh
scripts/check/env.sh
```

## 失败处理

- `[1]`/`[2]` → `source scripts/activate.sh` 后重跑；
- `[3]` → 安装 uv：`curl -LsSf https://astral.sh/uv/install.sh | sh`；
- `[4]`～`[10]` → 仓库根 `uv sync`；仍失败则检查 `uv.lock` 是否被改；
- `[9]` → 确认没有其它 venv 或 `PYTHONPATH` 抢先提供 `piper_collect`。

## 所属步骤

[00_环境配置/01_软件环境](../00_环境配置/01_软件环境.md)
