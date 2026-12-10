#!/usr/bin/env bash
# scripts/test.sh —— 在本仓 .venv 里运行 pytest，并隔离外部 PYTHONPATH 带来的插件污染。
#
# 为什么要这一层：
#   某些开发机（例如装了 ROS 2 的机器）会在 ~/.bashrc 里设置
#   PYTHONPATH=/opt/ros/<distro>/lib/python3.X/site-packages。pytest 启动时会沿着
#   PYTHONPATH 扫描已安装的 distribution，并把其中的 `pytest11` entry point 自动加载。
#   ROS 的 launch_testing 就注册了这样的入口，一旦它依赖的模块缺失，测试会在收集阶段
#   直接报错。本脚本在子进程里清空 PYTHONPATH 并关闭插件自动加载，只加载 pytest 内置插件。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$REPO"

usage() {
    cat <<EOF
用法：scripts/test.sh [pytest 参数...]

作用：
  用本仓 .venv 运行 pytest，隔离 PYTHONPATH 与第三方 pytest 插件。
  不带参数时默认执行 -m "not hardware"：会过滤掉 2 个真机用例，显示为
  deselected（不是 skipped）；显式 -m hardware 才跑它们，缺 configs 时才 skip。
  每个用例断言什么、失败说明什么：docs/00_快速开始.md 的「测试与验证」。

常用：
  scripts/test.sh                          # 无硬件测试（CI 同款）
  scripts/test.sh -m hardware              # 需要真实 CAN + 相机
  scripts/test.sh tests/test_00_env.py -v  # 单个文件
  scripts/test.sh --collect-only -q        # 只看会收集哪些用例

前置：
  已运行 uv sync（.venv 存在）。脚本不会替你创建环境。

环境变量：
  PIPER_TEST_KEEP_PYTHONPATH=1  保留调用者的 PYTHONPATH（调试用，可能再次触发插件报错）
  PIPER_TEST_TRACE=0            关闭逐用例追踪输出，只保留 pytest 原样输出
EOF
}

if [[ $# -eq 1 && ( "$1" == "-h" || "$1" == "--help" ) ]]; then
    usage
    exit 0
fi

if [[ ! -x "$REPO/.venv/bin/python" ]]; then
    echo "[FAIL] 未找到 .venv：$REPO/.venv" >&2
    echo "       下一步：在仓库根运行 uv sync" >&2
    exit 1
fi

args=("$@")
if [[ ${#args[@]} -eq 0 ]]; then
    args=(-m "not hardware")
fi

if [[ "${PIPER_TEST_KEEP_PYTHONPATH:-0}" == "1" ]]; then
    exec uv run --no-sync pytest "${args[@]}"
fi

exec env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
    uv run --no-sync pytest "${args[@]}"
