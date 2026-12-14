#!/usr/bin/env bash
# docs: docs/命令参考/check-env.md
# 软件环境自检：逐项判定工具链、插件与 CLI，输出 PASS/FAIL 并汇总退出码。
# 设计：只读、不依赖本机配置（PIPER_SKIP_LOCAL_ENV=1），可在无硬件机器与 CI 上重复运行。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PIPER_SKIP_LOCAL_ENV=1
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/env.sh [-h|--help]

选项：
  -h, --help   显示本帮助并退出

完整说明：docs/命令参考/check-env.md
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
        die "未知参数：$1"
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

# 1) PYTHONPATH
if [[ -z "${PYTHONPATH:-}" ]]; then
    pass "[1] PYTHONPATH 已清空"
else
    fail "[1] PYTHONPATH 非空（$PYTHONPATH）"
fi

# 2) 外部 venv
if [[ -z "${VIRTUAL_ENV:-}" ]]; then
    pass "[2] 未激活外部虚拟环境"
elif [[ "$(cd "$VIRTUAL_ENV" 2>/dev/null && pwd)" == "$REPO/.venv" ]]; then
    pass "[2] 当前虚拟环境就是本仓 .venv"
else
    fail "[2] 当前激活的是外部 venv（$VIRTUAL_ENV）"
fi

# 3) uv
HAVE_UV=0
if command -v uv >/dev/null 2>&1; then
    pass "[3] uv：$(command -v uv)"
    HAVE_UV=1
else
    fail "[3] uv 不在 PATH"
fi

# 4) .venv
HAVE_VENV=0
if [[ -d "$REPO/.venv" && -x "$REPO/.venv/bin/python" ]]; then
    pass "[4] .venv：$REPO/.venv"
    HAVE_VENV=1
else
    fail "[4] .venv 缺失或不完整：$REPO/.venv"
fi

READY=0
if ((HAVE_UV == 1 && HAVE_VENV == 1)); then
    READY=1
fi

# 5) Python 3.11
if ((READY == 1)); then
    if out=$(run_uv python -V 2>&1); then
        python_version=$(printf '%s\n' "$out" | tail -n 1)
        if [[ "$python_version" =~ ^Python\ 3\.11\. ]]; then
            pass "[5] Python 版本：$python_version"
        else
            fail "[5] Python 版本是 $python_version，需要 3.11.x"
        fi
    else
        fail "[5] uv run python -V 失败（$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "[5] Python 版本检查跳过：缺少 uv 或 .venv"
fi

# 6) lerobot
if ((READY == 1)); then
    if out=$(run_uv python -c 'import lerobot; print(lerobot.__version__)' 2>&1); then
        lerobot_version=$(printf '%s\n' "$out" | tail -n 1)
        if [[ "$lerobot_version" == "0.4.4" ]]; then
            pass "[6] lerobot 版本：$lerobot_version"
        else
            fail "[6] lerobot 版本是 $lerobot_version，需要 0.4.4"
        fi
    else
        fail "[6] 无法导入 lerobot（$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "[6] lerobot 版本检查跳过：缺少 uv 或 .venv"
fi

# 7) MotorsBusBase
if ((READY == 1)); then
    if out=$(run_uv python -c 'import lerobot.motors.motors_bus as m; assert hasattr(m, "MotorsBusBase"); print("ok")' 2>&1); then
        pass "[7] lerobot.motors.motors_bus.MotorsBusBase 存在"
    else
        fail "[7] 缺少 MotorsBusBase（$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "[7] MotorsBusBase 检查跳过：缺少 uv 或 .venv"
fi

# 8) piper_suite 与 pyyaml
if ((READY == 1)); then
    if out=$(run_uv python -c 'import importlib.util, yaml; from pathlib import Path; spec = importlib.util.find_spec("piper_suite"); print(Path(spec.origin).resolve() if spec and spec.origin else "")' 2>&1); then
        suite_origin=$(printf '%s\n' "$out" | tail -n 1)
        if [[ "$suite_origin" == "$REPO/src/"* ]]; then
            pass "[8] piper_suite 来自本仓：$suite_origin"
        else
            fail "[8] piper_suite 未从本仓 src/ 加载（实际：${suite_origin:-未找到}）"
        fi
    else
        fail "[8] 无法导入 piper_suite 或 yaml（$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "[8] piper_suite 检查跳过：缺少 uv 或 .venv"
fi

# 9) piper_collect 来源
if ((READY == 1)); then
    if out=$(run_uv python -c 'import importlib.util; from pathlib import Path; spec = importlib.util.find_spec("piper_collect"); print(Path(spec.origin).resolve() if spec and spec.origin else "")' 2>&1); then
        origin=$(printf '%s\n' "$out" | tail -n 1)
        if [[ "$origin" == "$REPO/src/"* ]]; then
            pass "[9] piper_collect 来自本仓：$origin"
        else
            fail "[9] piper_collect 未从本仓 src/ 加载（实际：${origin:-未找到}）"
        fi
    else
        fail "[9] 无法查找 piper_collect（$(printf '%s' "$out" | tail -n 1)）"
    fi
else
    fail "[9] piper_collect 来源检查跳过：缺少 uv 或 .venv"
fi

# 10) CLI 入口
if ((READY == 1)); then
    if [[ -x "$REPO/.venv/bin/piper-suite" ]]; then
        if run_uv piper-suite --help >/dev/null 2>&1; then
            pass "[10] 统一 CLI：piper-suite --help"
        else
            fail "[10] piper-suite --help 执行失败"
        fi
    else
        fail "[10] 统一 CLI 不存在：$REPO/.venv/bin/piper-suite"
    fi

    if [[ -x "$REPO/.venv/bin/piper-collect" ]]; then
        if run_uv piper-collect --help >/dev/null 2>&1; then
            pass "[10] 采集器 CLI：piper-collect --help"
        else
            fail "[10] piper-collect --help 执行失败"
        fi
    else
        fail "[10] 采集器 CLI 不存在：$REPO/.venv/bin/piper-collect"
    fi

    if [[ -x "$REPO/.venv/bin/piper-check" ]]; then
        if run_uv piper-check --help >/dev/null 2>&1; then
            pass "[10] 校验器 CLI：piper-check --help"
        else
            fail "[10] piper-check --help 执行失败"
        fi
    else
        fail "[10] 校验器 CLI 不存在：$REPO/.venv/bin/piper-check"
    fi
else
    fail "[10] CLI 检查跳过：缺少 uv 或 .venv"
fi

# 11) 环境层用例
if ((READY == 1)); then
    say "运行环境层用例：tests/test_00_env.py"
    if run_pytest -q tests/test_00_env.py; then
        pass "[11] 环境层用例通过"
    else
        fail "[11] 环境层用例未通过"
    fi
fi

echo
printf '汇总：PASS=%s FAIL=%s\n' "$PASSED" "$FAILED"
if ((FAILED > 0)); then
    printf '[错误] 环境自检未通过\n' >&2
    exit 1
fi

say "环境自检全部通过。"
