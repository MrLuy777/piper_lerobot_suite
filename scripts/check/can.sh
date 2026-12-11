#!/usr/bin/env bash
# docs: docs/命令参考/check-can.md
# 只读检查 CAN 链路：接口存在、state UP、bitrate 1000000、控制器 ERROR-ACTIVE。
# 设计：只执行 ip 查询，不 up/down、不改比特率。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/can.sh [--can <名称>]

选项：
  --can <名称>   CAN 接口，默认 $PIPER_CAN
  -h, --help     显示本帮助并退出

完整说明：docs/命令参考/check-can.md
EOF
}

CAN="$PIPER_CAN"
while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --can)
            [[ $# -ge 2 ]] || die "--can 需要一个接口名"
            CAN="$2"
            shift 2
            ;;
        --can=*)
            CAN="${1#*=}"
            shift
            ;;
        *)
            die "未知参数：$1"
            ;;
    esac
done

[[ -n "$CAN" ]] || die "CAN 接口名为空"
command -v ip >/dev/null 2>&1 || die "缺少 ip 命令（iproute2）"

if ! details="$(ip -details link show "$CAN" 2>&1)"; then
    die "接口 $CAN 不存在或无法查询：$(printf '%s' "$details" | head -n 1)"
fi

FAILED=0
check() {
    local label="$1" pattern="$2"
    if printf '%s\n' "$details" | grep -q "$pattern"; then
        printf '[PASS] %s\n' "$label"
    else
        printf '[FAIL] %s\n' "$label" >&2
        FAILED=$((FAILED + 1))
    fi
}

check "state UP" 'state UP'
check "bitrate 1000000" 'bitrate 1000000'
check "ERROR-ACTIVE" 'can state ERROR-ACTIVE'

echo
if ((FAILED > 0)); then
    printf '[错误] CAN 链路检查未通过：%s 项\n' "$FAILED" >&2
    exit 1
fi

say "CAN 链路健康（$CAN，1 Mbit，ERROR-ACTIVE）。"
