#!/usr/bin/env bash
# scripts/check/can.sh —— 只读检查 CAN 链路状态（不 up、不 down、不改比特率）。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/can.sh [--can <名称>] [选项]

作用：
  第 4 步（CAN 链路）的验收：确认接口已 UP、比特率正确、控制器处于 ERROR-ACTIVE。
  只读：只执行 ip 查询，不会 up/down，也不会改比特率。

判据（三条全满足才算通过）：
  state UP
  bitrate 1000000
  can state ERROR-ACTIVE

选项：
  --can <名称>   CAN 接口，默认取 PIPER_CAN（当前：$PIPER_CAN）
  -h, --help     显示本帮助并退出

退出码：
  0  链路健康
  1  接口缺失 / 未 UP / 比特率不对 / 控制器不在 ERROR-ACTIVE

示例：
  scripts/check/can.sh
  scripts/check/can.sh --can can0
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
            [[ $# -ge 2 ]] || die "--can 需要一个接口名（例如 can0）" "用 scripts/check/can.sh --help 查看用法"
            CAN="$2"
            shift 2
            ;;
        --can=*)
            CAN="${1#*=}"
            shift
            ;;
        *)
            die "未知参数：$1" "用 scripts/check/can.sh --help 查看用法"
            ;;
    esac
done

[[ -n "$CAN" ]] || die "CAN 接口名为空。" "用 --can can0 指定，或修改 configs/local.env 的 PIPER_CAN"
command -v ip >/dev/null 2>&1 || die "缺少 ip 命令（iproute2）。" "先安装 iproute2"

details="$(ip -details link show "$CAN" 2>&1)" || {
    printf '[错误] 接口 %s 不存在或无法查询。\n' "$CAN" >&2
    printf '       下一步：确认 USB-CAN 已插好（lsusb）；CAN 名以 ip -br link show type can 为准。\n' >&2
    exit 1
}

FAILED=0
check() {
    local label="$1" pattern="$2" hint="$3"
    if printf '%s\n' "$details" | grep -q "$pattern"; then
        printf '[PASS] %s\n' "$label"
    else
        printf '[FAIL] %s；%s\n' "$label" "$hint" >&2
        FAILED=$((FAILED + 1))
    fi
}

check "state UP" 'state UP' "下一步：sudo ip link set $CAN up（波特率见 docs/00_环境配置/04_CAN链路.md）"
check "bitrate 1000000" 'bitrate 1000000' "下一步：ip link set $CAN down 后重设 type can bitrate 1000000"
check "ERROR-ACTIVE" 'can state ERROR-ACTIVE' "BUS-OFF/ERROR-PASSIVE：查终端电阻、CAN_H/CAN_L、比特率"

echo
if ((FAILED > 0)); then
    printf '[错误] CAN 链路检查未通过：%s 项。\n' "$FAILED" >&2
    exit 1
fi

say "CAN 链路健康（$CAN，1 Mbit，ERROR-ACTIVE）。"
say "下一步：换到 01_数据采集/01 冒烟，运行 scripts/check/probe.sh"
