#!/usr/bin/env bash
# docs: docs/命令参考/check-probe.md
# 冒烟检查：先跑离线契约用例，再调用 piper-collect probe 只读探测四路 CAN 流与两路相机。
# 设计：不使能机械臂、不改 CAN、不写数据集；--offline 时不接触真机。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/probe.sh [选项]

选项：
  --can <名称>        CAN 接口，默认 $PIPER_CAN
  --duration <秒>     probe 时长，默认 3
  --preview           打开预览窗口（external 左、wrist 右）
  --offline           只跑离线契约用例，不接触真机
  -h, --help          显示本帮助并退出

完整说明：docs/命令参考/check-probe.md
EOF
}

CAN="$PIPER_CAN"
DURATION=3
PREVIEW=0
OFFLINE=0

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
        --duration)
            [[ $# -ge 2 ]] || die "--duration 需要一个秒数"
            DURATION="$2"
            shift 2
            ;;
        --duration=*)
            DURATION="${1#*=}"
            shift
            ;;
        --preview)
            PREVIEW=1
            shift
            ;;
        --offline)
            OFFLINE=1
            shift
            ;;
        *)
            die "未知参数：$1"
            ;;
    esac
done

[[ -n "$CAN" ]] || die "CAN 接口名为空"
[[ "$DURATION" =~ ^[0-9]+([.][0-9]+)?$ ]] || die "probe 时长必须是非负数字，当前为：$DURATION"
awk -v value="$DURATION" 'BEGIN { exit !(value > 0) }' || die "probe 时长必须大于 0，当前为：$DURATION"
[[ "$PIPER_FPS" =~ ^[1-9][0-9]*$ ]] || die "PIPER_FPS 必须是正整数，当前为：$PIPER_FPS"

need_uv
need_venv
need_cmd piper-collect

say "运行冒烟层离线用例：tests/test_02_offline_pipeline.py tests/test_04_probe_contract.py"
run_pytest -q tests/test_02_offline_pipeline.py tests/test_04_probe_contract.py ||
    die "冒烟层离线用例未通过"
if ((OFFLINE == 1)); then
    say "离线用例通过（未接触真机）。"
    exit 0
fi

read_cameras

CMD=(
    uv run --no-sync piper-collect probe
    --can "$CAN"
    --duration "$DURATION"
    --external-camera "$CAM_EXT"
    --wrist-camera "$CAM_WRI"
    --width "$CAM_WIDTH"
    --height "$CAM_HEIGHT"
    --fps "$PIPER_FPS"
    --camera-fps "$CAM_FPS"
)
((PREVIEW == 1)) && CMD+=(--preview)

printf '\n开始前确认：\n'
printf '  1. 两路相机没有被其它程序占用。\n'
printf '  2. 回车后立刻小幅带动主臂和夹爪 1 秒。\n\n'
if ! read -r -p "按回车开始 ${DURATION}s probe（Ctrl+C 取消）..." _; then
    say "未读取到确认（输入已结束），已取消 probe。"
    exit 0
fi

say "将执行："
printf '  '
printf '%q ' "${CMD[@]}"
printf '\n'

set +e
"${CMD[@]}"
status=$?
set -e

if ((status == 0)); then
    say "probe 通过。"
else
    printf '\n[错误] probe 失败，退出码 %s\n' "$status" >&2
fi

exit "$status"
