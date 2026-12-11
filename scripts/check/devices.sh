#!/usr/bin/env bash
# docs: docs/命令参考/check-devices.md
# 只读检查设备节点：至少一块 CAN 网卡、至少两台 USB 相机设备。
# 设计：不配 CAN、不打开相机；急停/固定/上电顺序/主从角色只能人工确认。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/devices.sh [-h|--help]

选项：
  -h, --help   显示本帮助并退出

完整说明：docs/命令参考/check-devices.md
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
pass() { printf '[PASS] %s\n' "$*"; }
fail() {
    printf '[FAIL] %s\n' "$*" >&2
    FAILED=$((FAILED + 1))
}

# 1) CAN 网卡
if command -v ip >/dev/null 2>&1; then
    can_links="$(ip -br link show type can 2>/dev/null || true)"
    if [[ -n "$can_links" ]]; then
        pass "[1] CAN 网卡：$(printf '%s\n' "$can_links" | awk '{print $1}' | paste -sd',' -)"
    else
        fail "[1] 没有任何 CAN 网卡"
    fi
else
    fail "[1] 缺少 ip 命令（iproute2）"
fi

# 2) 相机设备（按物理设备分组，不看 by-id 链接）
if ! command -v v4l2-ctl >/dev/null 2>&1; then
    fail "[2] 缺少 v4l2-ctl（v4l-utils）"
else
    devices="$(v4l2-ctl --list-devices 2>/dev/null | grep -E '^[^[:space:]].*\(usb-[^)]*\):$' || true)"
    count=$(printf '%s\n' "$devices" | grep -c . || true)
    if ((count >= 2)); then
        pass "[2] USB 相机设备 $count 台："
        printf '%s\n' "$devices" | sed 's/^/       /'
        say "注意：这里只确认“设备出现”，两路是否彩色看 03_硬件信息 的格式检查。"
    else
        fail "[2] 只发现 $count 台 USB 相机设备（需要 2 台）"
    fi
fi

echo
if ((FAILED > 0)); then
    printf '[错误] 设备就绪检查未通过：%s 项\n' "$FAILED" >&2
    exit 1
fi

say "设备节点齐全。以下 4 项需人工确认："
say "  1) 急停按钮可用，工作空间内无人"
say "  2) 机械臂固定牢靠"
say "  3) 上电顺序：先从臂、再主臂，已等待数秒"
say "  4) 主从角色已由原厂程序设好（本仓不设置角色）"
