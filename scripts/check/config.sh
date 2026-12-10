#!/usr/bin/env bash
# scripts/check/config.sh —— 环境与配置自检（只检查、只提示，不创建环境、不碰硬件）。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/env.sh"

usage() {
    cat <<EOF
用法：scripts/check/config.sh [-h|--help]

作用：
  检查 uv、仓库 .venv、configs/local.env、configs/cameras.toml 是否就绪，
  并尝试打印 piper-collect 的帮助关键行。不创建环境、不配置 CAN、不打开相机。

参数：
  -h, --help   显示本帮助并退出

检查项与判据：
  uv            必须在 PATH 中；缺失时给出安装命令
  .venv         必须存在且含 bin/python；缺失时提示运行 uv sync
  local.env     存在则 PASS；缺失时打印复制命令（TODO，不阻断 00 退出）
  cameras.toml  存在则 PASS；缺失时打印复制命令（TODO，不阻断 00 退出）
  piper-collect 可选：能执行 --help 时打印前几行，否则提示先 uv sync

退出码：
  0  uv 与 .venv 就绪；配置缺失只打印 TODO（按 cp 命令补齐后重跑）
  1  uv 或 .venv 缺失（先修环境，脚本不会代建）

示例：
  scripts/check/config.sh
  scripts/check/config.sh --help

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
        die "未知参数：$1" "用 scripts/check/config.sh --help 查看用法"
        ;;
esac

FAILED=0
PENDING=0

pass() { printf 'PASS  %s\n' "$*"; }
fail() {
    printf 'FAIL  %s\n' "$*" >&2
    FAILED=$((FAILED + 1))
}
pending() {
    printf 'TODO  %s\n' "$*"
    PENDING=$((PENDING + 1))
}
info() { printf 'INFO  %s\n' "$*"; }

say "仓库根：$REPO"

# 1) uv
if command -v uv >/dev/null 2>&1; then
    pass "uv 已安装：$(command -v uv)"
else
    fail "未找到 uv 命令"
    printf '      下一步：curl -LsSf https://astral.sh/uv/install.sh | sh\n' >&2
    printf '              重新打开终端后，在仓库根运行：uv sync\n' >&2
fi

# 2) .venv
if [[ -d "$REPO/.venv" && -x "$REPO/.venv/bin/python" ]]; then
    pass "虚拟环境存在：$REPO/.venv"
else
    fail "缺少可用的 .venv；请先运行 uv sync（$REPO/.venv）"
    printf '      下一步：cd "%s" && uv sync\n' "$REPO" >&2
    printf '              本脚本不会替你创建环境。\n' >&2
fi

# 3) configs/local.env
if [[ -f "$REPO/configs/local.env" ]]; then
    pass "本机配置存在：configs/local.env"
else
    pending "缺少 configs/local.env"
    printf '      下一步：cp "%s/configs/local.env.example" "%s/configs/local.env"\n' "$REPO" "$REPO" >&2
    printf '              然后按注释修改；该文件已被 .gitignore 忽略。\n' >&2
fi

# 4) configs/cameras.toml
if [[ -f "$REPO/configs/cameras.toml" ]]; then
    pass "相机配置存在：configs/cameras.toml"
else
    pending "缺少 configs/cameras.toml"
    printf '      下一步：cp "%s/configs/cameras.example.toml" "%s/configs/cameras.toml"\n' "$REPO" "$REPO" >&2
    printf '              然后用 ls -l /dev/v4l/by-id/ 填 path；该文件已被 .gitignore 忽略。\n' >&2
fi

# 5) piper-collect --help（能执行才打印关键行）
if command -v uv >/dev/null 2>&1 && [[ -x "$REPO/.venv/bin/python" ]] && [[ -x "$REPO/.venv/bin/piper-collect" ]]; then
    if help_out="$(uv run --no-sync piper-collect --help 2>&1)"; then
        say "piper-collect --help 关键行："
        printf '%s\n' "$help_out" | sed -n '1,24p'
    else
        info "piper-collect 存在但 --help 执行失败；可重跑 uv sync 后再试。"
        printf '%s\n' "$help_out" | sed -n '1,8p' >&2
    fi
else
    info "piper-collect 尚不可用；先完成上面的 uv sync 再重跑本脚本。"
fi

# 6) 配置层用例（configs/*.example 的 schema，不依赖本机配置）
if command -v uv >/dev/null 2>&1 && [[ -x "$REPO/.venv/bin/python" ]]; then
    say "运行配置层用例：tests/test_03_config.py"
    if run_pytest -q tests/test_03_config.py; then
        say "配置层用例通过：tests/test_03_config.py"
    else
        printf '[错误] 配置层用例未通过；先按上面的 pytest 输出修 schema。\n' >&2
        exit 1
    fi
fi

echo
if ((FAILED > 0)); then
    say "环境自检未通过：$FAILED 项需要处理。按上面的“下一步”修复后重跑 scripts/check/config.sh。"
    exit 1
fi

if ((PENDING > 0)); then
    say "uv 与 .venv 已就绪；还有 $PENDING 项配置待补齐（见上面的 TODO）。"
    say "按 cp 命令复制并填写后，重跑 scripts/check/config.sh 确认，再进入 scripts/check/probe.sh。"
    exit 0
fi

say "自检通过。下一步：scripts/check/probe.sh（会提示你带动主臂和夹爪，然后做 3 秒只读 probe）。"
