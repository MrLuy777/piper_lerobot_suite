#!/usr/bin/env bash
# scripts/check/software.sh —— 无硬件环境自检：逐条 PASS/FAIL，最后汇总退出码。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# 本自检只关心工具链，与用户本机 PIPER_* 值无关；避免 local.env 语法问题干扰自检。
PIPER_SKIP_LOCAL_ENV=1
# shellcheck disable=SC1091
source "$REPO/scripts/env.sh"

usage() {
    cat <<EOF
用法：scripts/check/software.sh [-h|--help]

作用：
  在不接触硬件的前提下，逐条检查 Python 版本、LeRobot 版本、MotorsBusBase、
  piper_follower 插件注册、vendored piper_collect 的加载位置、CLI 入口是否可执行。
  每条打印 PASS/FAIL，最后汇总；全部 PASS 才返回 0。

检查项：
  1. uv 在 PATH 中
  2. 仓库根 .venv 存在且含 bin/python
  3. uv run python -V 为 3.11.x
  4. lerobot 版本 == 0.4.4
  5. import lerobot.motors.motors_bus as m; hasattr(m, "MotorsBusBase")
  6. register_third_party_plugins() 后 RobotConfig.get_choice_class("piper_follower")
  7. find_spec("piper_collect").origin 指向本仓 src/
  8. 采集器 CLI 与 piper-check --help 可执行
     （采集器入口是 piper-collect，由 pyproject.toml 的 [project.scripts] 提供）

退出码：
  0  全部 PASS
  1  至少一条 FAIL（按该行提示处理）

示例：
  scripts/check/software.sh
  scripts/check/software.sh --help

$(env_help)
EOF
}

case "${1:-}" in
    -h | --help)
        usage
        exit 0
        ;;
    "")
        ;;
    *)
        die "未知参数：$1" "用 scripts/check/software.sh --help 查看用法"
        ;;
esac

PASSED=0
FAILED=0

pass() {
    printf 'PASS  %s\n' "$*"
    PASSED=$((PASSED + 1))
}

fail() {
    printf 'FAIL  %s\n' "$*" >&2
    FAILED=$((FAILED + 1))
}

run_uv() { uv run --no-sync "$@"; }

# 0) 环境隔离（决定后面所有检查是否有意义）
if [[ -z "${PYTHONPATH:-}" ]]; then
    pass "PYTHONPATH 已清空"
else
    fail "PYTHONPATH 非空（$PYTHONPATH）；下一步：source scripts/activate.sh（装了 ROS 的机器必须做这一步）"
fi

if [[ -z "${VIRTUAL_ENV:-}" ]]; then
    pass "未激活外部虚拟环境"
elif [[ "$(cd "$VIRTUAL_ENV" 2>/dev/null && pwd)" == "$REPO/.venv" ]]; then
    pass "当前虚拟环境就是本仓 .venv"
else
    fail "当前激活的是外部 venv（$VIRTUAL_ENV）；下一步：deactivate 或 source scripts/activate.sh"
fi

# 1) uv
HAVE_UV=0
if command -v uv >/dev/null 2>&1; then
    pass "uv 存在：$(command -v uv)"
    HAVE_UV=1
else
    fail "uv 不存在；下一步：curl -LsSf https://astral.sh/uv/install.sh | sh，然后重开终端并 uv sync"
fi

# 2) .venv
HAVE_VENV=0
if [[ -d "$REPO/.venv" && -x "$REPO/.venv/bin/python" ]]; then
    pass ".venv 存在：$REPO/.venv"
    HAVE_VENV=1
else
    fail ".venv 缺失或不完整；下一步：cd \"$REPO\" && uv sync"
fi

CAN_RUN=0
if ((HAVE_UV == 1 && HAVE_VENV == 1)); then
    CAN_RUN=1
fi

# 3) Python 3.11
if ((CAN_RUN == 1)); then
    if out=$(run_uv python -V 2>&1); then
        python_version=$(printf '%s\n' "$out" | tail -n 1)
        if [[ "$python_version" =~ ^Python\ 3\.11\. ]]; then
            pass "Python 版本：$python_version"
        else
            fail "Python 版本是 $python_version，需要 3.11.x；下一步：删除 .venv 后重新 uv sync"
        fi
    else
        fail "uv run python -V 失败；下一步：uv sync（输出：$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "Python 版本检查跳过：缺少 uv 或 .venv；先 uv sync"
fi

# 4) lerobot 0.4.4
if ((CAN_RUN == 1)); then
    if out=$(run_uv python -c 'import lerobot; print(lerobot.__version__)' 2>&1); then
        lerobot_version=$(printf '%s\n' "$out" | tail -n 1)
        if [[ "$lerobot_version" == "0.4.4" ]]; then
            pass "lerobot 版本：$lerobot_version"
        else
            fail "lerobot 版本是 $lerobot_version，需要 0.4.4；下一步：在仓库根运行 uv sync（检查 uv.lock 是否被改）"
        fi
    else
        fail "无法导入 lerobot；下一步： uv sync（输出：$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "lerobot 版本检查跳过：缺少 uv 或 .venv；先 uv sync"
fi

# 5) MotorsBusBase
if ((CAN_RUN == 1)); then
    if out=$(run_uv python -c 'import lerobot.motors.motors_bus as m; assert hasattr(m, "MotorsBusBase"); print("ok")' 2>&1); then
        pass "lerobot.motors.motors_bus.MotorsBusBase 存在"
    else
        fail "缺少 MotorsBusBase（lerobot 版本可能不是 0.4.4）；下一步：uv sync（输出：$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "MotorsBusBase 检查跳过：缺少 uv 或 .venv；先 uv sync"
fi

# 6) 第三方插件注册
if ((CAN_RUN == 1)); then
    if out=$(run_uv python - <<'PY' 2>&1
from lerobot.robots import RobotConfig
from lerobot.utils.import_utils import register_third_party_plugins

register_third_party_plugins()
try:
    cls = RobotConfig.get_choice_class("piper_follower")
except Exception as exc:
    print(f"注册失败：{type(exc).__name__}: {exc}")
    raise SystemExit(1)
print(f"{cls.__module__}.{cls.__name__}")
PY
    ); then
        pass "piper_follower 已注册：$(printf '%s\n' "$out" | tail -n 1)"
    else
        fail "piper_follower 未注册；下一步：uv sync，确认 lerobot-robot-wego-piper==0.3.1 已安装（输出：$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "插件注册检查跳过：缺少 uv 或 .venv；先 uv sync"
fi

# 7) piper_collect 必须从本仓 src/ 加载
if ((CAN_RUN == 1)); then
    if out=$(run_uv python -c 'import importlib.util; from pathlib import Path; spec = importlib.util.find_spec("piper_collect"); print(Path(spec.origin).resolve() if spec and spec.origin else "")' 2>&1); then
        origin=$(printf '%s\n' "$out" | tail -n 1)
        if [[ "$origin" == "$REPO/src/"* ]]; then
            pass "piper_collect 来自本仓：$origin"
        else
            fail "piper_collect 未从本仓 src/ 加载（实际：${origin:-未找到}）；下一步：确认 pyproject.toml 的 [tool.setuptools.packages.find] where=[\"src\"]，再 uv sync"
        fi
    else
        fail "无法查找 piper_collect；下一步：uv sync（输出：$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "piper_collect 来源检查跳过：缺少 uv 或 .venv；先 uv sync"
fi

# 8) CLI 入口
if ((CAN_RUN == 1)); then
    # 采集器：本仓唯一的入口名是 piper-collect
    if [[ -x "$REPO/.venv/bin/piper-collect" ]]; then
        if help_out=$(run_uv piper-collect --help 2>&1); then
            pass "采集器 CLI 可执行：piper-collect --help"
        else
            fail "piper-collect --help 执行失败；下一步：uv sync（输出：$(printf '%s' "$help_out" | tail -n 1)）"
        fi
    else
        fail "采集器 CLI 不存在：$REPO/.venv/bin/piper-collect；下一步：uv sync"
    fi

    # 校验器
    if [[ -x "$REPO/.venv/bin/piper-check" ]]; then
        if help_out=$(run_uv piper-check --help 2>&1); then
            pass "校验器 CLI 可执行：piper-check --help"
        else
            fail "piper-check --help 执行失败；下一步：uv sync（输出：$(printf '%s' "$help_out" | tail -n 1)）"
        fi
    else
        fail "piper-check 不存在；下一步：uv sync"
    fi
else
    fail "CLI 检查跳过：缺少 uv 或 .venv；先 uv sync"
fi

# 9) 环境层用例（tests/test_00_env.py）
if ((CAN_RUN == 1)); then
    say "运行环境层用例：tests/test_00_env.py"
    if run_pytest -q tests/test_00_env.py; then
        pass "环境层用例通过：tests/test_00_env.py"
    else
        fail "环境层用例未通过；先按上面的 pytest 输出修复环境"
    fi
fi

echo
printf '汇总：PASS=%s FAIL=%s\n' "$PASSED" "$FAILED"
if ((FAILED > 0)); then
    printf '[错误] 环境自检未通过。按上面的“下一步”修复后重跑：scripts/check/software.sh\n' >&2
    exit 1
fi

say "环境自检全部通过。硬件相关检查请用 scripts/check/probe.sh（需在硬件现场运行）。"
