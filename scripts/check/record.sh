#!/usr/bin/env bash
# scripts/check/record.sh —— 正式采集前的验收：采集器离线用例 + 设备就绪。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/env.sh"

usage() {
    cat <<EOF
用法：scripts/check/record.sh [选项]

作用：
  第 3 步（正式采集）的验收前置：确认采集器代码没退化、设备与配置就绪。
  不录数据、不写盘；真正采集用 scripts/run/record.sh。

检查项与判据：
  采集器用例   tests/test_piper_collect.py（17）+ tests/test_sampling_timing.py（4）全绿
  相机配置     configs/cameras.toml 可解析、两路节点存在、两段取图参数一致
  CAN 链路     $PIPER_CAN 处于 state UP

选项：
  -h, --help   显示本帮助并退出

退出码：
  0  可以开始采集
  1  用例失败 / 配置缺失 / 链路未 UP

示例：
  scripts/check/record.sh
EOF
}

case "${1:-}" in
    -h | --help)
        usage
        exit 0
        ;;
    "") ;;
    *)
        die "未知参数：$1" "用 scripts/check/record.sh --help 查看用法"
        ;;
esac

need_uv
need_venv
need_cmd piper-collect

say "运行采集器离线用例：tests/test_piper_collect.py tests/test_sampling_timing.py"
run_pytest -q tests/test_piper_collect.py tests/test_sampling_timing.py \
    || die "采集器离线用例未通过" "先修采集器或时序逻辑，再上真机。"

# 相机配置 + 设备节点（read_cameras 会逐项报错）
read_cameras

# CAN 链路（只读）
if command -v ip >/dev/null 2>&1; then
    if ip -details link show "$PIPER_CAN" 2>/dev/null | grep -q 'state UP'; then
        say "CAN 链路：$PIPER_CAN state UP"
    else
        die "CAN 接口 $PIPER_CAN 未 UP。" "先完成 00_环境配置/04_CAN链路：sudo ip link set $PIPER_CAN up" "或运行：scripts/check/can.sh"
    fi
else
    die "缺少 ip 命令（iproute2）。" "先安装 iproute2"
fi

say "可以开始采集。下一步：scripts/run/record.sh --task \"$PIPER_TASK\" --episodes 3"
