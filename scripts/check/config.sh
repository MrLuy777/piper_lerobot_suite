#!/usr/bin/env bash
# docs: docs/命令参考/check-config.md
# 配置自检：uv、.venv、configs/local.env、configs/cameras.toml 是否就绪。
# 设计：只检查、只提示，不创建环境、不配 CAN、不打开相机；配置缺失记为 TODO，不阻断。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/config.sh [-h|--help]

选项：
  -h, --help   显示本帮助并退出

完整说明：docs/命令参考/check-config.md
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
    pass "[1] uv：$(command -v uv)"
else
    fail "[1] uv 不在 PATH"
fi

# 2) .venv
if [[ -d "$REPO/.venv" && -x "$REPO/.venv/bin/python" ]]; then
    pass "[2] .venv：$REPO/.venv"
else
    fail "[2] .venv 缺失或不完整：$REPO/.venv"
fi

# 3) local.env
if [[ -f "$REPO/configs/local.env" ]]; then
    pass "[3] configs/local.env"
else
    pending "[3] 缺少 configs/local.env"
fi

# 4) cameras.toml
if [[ -f "$REPO/configs/cameras.toml" ]]; then
    pass "[4] configs/cameras.toml"
else
    pending "[4] 缺少 configs/cameras.toml"
fi

# 5) piper-collect --help
if command -v uv >/dev/null 2>&1 && [[ -x "$REPO/.venv/bin/python" ]] && [[ -x "$REPO/.venv/bin/piper-collect" ]]; then
    if help_out="$(uv run --no-sync piper-collect --help 2>&1)"; then
        say "piper-collect --help："
        printf '%s\n' "$help_out" | sed -n '1,24p'
    else
        info "[5] piper-collect 存在但 --help 执行失败"
        printf '%s\n' "$help_out" | sed -n '1,8p' >&2
    fi
else
    info "[5] piper-collect 尚不可用"
fi

# 6) 配置层用例
if command -v uv >/dev/null 2>&1 && [[ -x "$REPO/.venv/bin/python" ]]; then
    say "运行配置层用例：tests/test_03_config.py"
    if run_pytest -q tests/test_03_config.py; then
        say "配置层用例通过。"
    else
        printf '[错误] 配置层用例未通过\n' >&2
        exit 1
    fi
fi

echo
if ((FAILED > 0)); then
    say "配置自检未通过：$FAILED 项"
    exit 1
fi

if ((PENDING > 0)); then
    say "uv 与 .venv 已就绪；$PENDING 项配置待补齐。"
    exit 0
fi

say "配置自检通过。"
