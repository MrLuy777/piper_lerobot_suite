#!/usr/bin/env bash
# docs: docs/命令参考/check-record.md
# 正式采集前验收：采集器离线用例、相机配置、CAN 链路。
# 设计：不录数据、不写盘、不打开相机；链路只做 ip 查询。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/record.sh [-h|--help]

选项：
  -h, --help   显示本帮助并退出

完整说明：docs/命令参考/check-record.md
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

need_uv
need_venv
need_cmd piper-collect

say "运行采集器离线用例：tests/test_piper_collect.py tests/test_sampling_timing.py"
run_pytest -q tests/test_piper_collect.py tests/test_sampling_timing.py ||
    die "采集器离线用例未通过"

read_cameras

if ! command -v ip >/dev/null 2>&1; then
    die "缺少 ip 命令（iproute2）"
fi
if ip -details link show "$PIPER_CAN" 2>/dev/null | grep -q 'state UP'; then
    say "CAN 链路：$PIPER_CAN state UP"
else
    die "CAN 接口 $PIPER_CAN 未 UP"
fi

say "采集前置检查通过。"
