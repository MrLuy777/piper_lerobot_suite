# activate.sh

进入项目环境。脚本：[scripts/activate.sh](../../scripts/activate.sh)

## 用途

让本仓 `.venv` 成为唯一解释器，排除机器上其他 Python 环境的干扰。必须 `source`，不能直接执行。

## 用法

```bash
source scripts/activate.sh
```

## 行为

| # | 动作 | 目的 |
|---|---|---|
| 1 | 清空 `PYTHONPATH` | 排除 ROS `setup.bash` 等塞进来的路径 |
| 2 | 取消外部 `VIRTUAL_ENV` 并从 `PATH` 移除 | 避免 uv 报环境不匹配、误用旧解释器 |
| 3 | `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` | 不让第三方 pytest 插件参与 |
| 4 | 把 `.venv/bin` 前置 | 优先用本仓解释器与 CLI |
| 5 | source `scripts/lib.sh` | 加载 `PIPER_*` 与工具函数 |
| 6 | 打印 repo / python / lerobot 版本 | 确认当前 shell 状态 |

## 退出码

无（`source` 入口）。`.venv` 不存在时只提示，不创建。

## 示例

```bash
source scripts/activate.sh
uv run piper-collect --help
```

## 失败处理

- 提示“尚未创建 .venv” → 在仓库根运行 `uv sync`；
- 反复被外部 venv 影响 → 开新终端后重新 `source`，不要叠加多个项目的 activate；
- 需要恢复原环境 → 开新 shell；`activate.sh` 不提供撤销。

## 所属步骤

[00_环境配置/01_软件环境](../00_环境配置/01_软件环境.md)
