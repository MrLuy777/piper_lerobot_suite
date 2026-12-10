#!/usr/bin/env bash
# scripts/check/devices.sh —— 只读检查机械臂与相机是否已出现在系统里（不配 CAN、不打开相机）。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/devices.sh [选项]

作用：
  第 2 步（组装与上电）的验收：确认上电后系统里出现了 CAN 网卡和两路彩色相机节点。
  只读：不配 CAN、不打开相机、不使能机械臂。

检查项与判据：
  CAN 网卡      ip -br link show type can 至少有一块（期望 $PIPER_CAN）
  相机节点      /dev/v4l/by-id/ 下至少有两条 -video-index0 链接（对应 external / wrist）

无法自动判定的部分（必须人工确认）：
  - 急停按钮可用、工作空间内无人
  - 机械臂固定牢靠
  - 上电顺序：先从臂、再主臂，等数秒
  - 主从角色已由原厂程序设好

选项：
  -h, --help   显示本帮助并退出

退出码：
  0  设备节点齐全
  1  缺少 CAN 网卡或相机节点（按提示检查接线与上电）

示例：
  scripts/check/devices.sh
EOF
}

case "${1:-}" in
    -h | --help)
        usage
        exit 0
        ;;
    "") ;;
    *)
        die "未知参数：$1" "用 scripts/check/devices.sh --help 查看用法"
        ;;
esac

FAILED=0
fail() { printf '[FAIL] %s\n' "$*" >&2; FAILED=$((FAILED + 1)); }
pass() { printf '[PASS] %s\n' "$*"; }

# 1) CAN 网卡
if command -v ip >/dev/null 2>&1; then
    can_links="$(ip -br link show type can 2>/dev/null || true)"
    if [[ -n "$can_links" ]]; then
        pass "CAN 网卡存在：$(printf '%s\n' "$can_links" | awk '{print $1}' | paste -sd',' -)"
    else
        fail "没有任何 CAN 网卡；下一步：查 USB-CAN 适配器与 lsusb，再重新上电"
    fi
else
    fail "缺少 ip 命令（iproute2）；先安装 iproute2"
fi

# 2) 相机节点
by_id=/dev/v4l/by-id
if [[ -d "$by_id" ]]; then
    cameras="$(find "$by_id" -maxdepth 1 -type l 2>/dev/null | sort || true)"
    count=$(printf '%s\n' "$cameras" | grep -c . || true)
    if ((count >= 2)); then
        pass "by-id 链接 $count 条：$(printf '%s\n' "$cameras" | xargs -r -n1 basename | paste -sd',' -)"
        say "注意：by-id 有链接不代表都是彩色节点（可能是深度/IR/metadata）；彩色节点在下一步 03_硬件信息 按格式确认。"
    else
        fail "by-id 链接只有 $count 条（需要 2 条以上）；下一步：插好两路相机并上电，再 ls -l /dev/v4l/by-id/"
    fi
else
    fail "$by_id 不存在；相机未插入或未上电"
fi

echo
if ((FAILED > 0)); then
    printf '[错误] 设备就绪检查未通过：%s 项。\n' "$FAILED" >&2
    exit 1
fi

say "设备节点齐全。人工确认以下 4 项后再进入下一步："
say "  1) 急停按钮可用，工作空间内无人"
say "  2) 机械臂固定牢靠"
say "  3) 上电顺序：先从臂、再主臂，已等待数秒"
say "  4) 主从角色已由原厂程序设好（本仓不设置角色）"
say "下一步：scripts/check/config.sh（填写 configs/cameras.toml 与 configs/local.env）"
