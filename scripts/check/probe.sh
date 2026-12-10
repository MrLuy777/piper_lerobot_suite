#!/usr/bin/env bash
# scripts/check/probe.sh —— 只读检查 CAN 四路数据流与两路相机是否能同步出图。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/probe.sh [选项]

作用：
  调用 piper-collect probe 做只读探测：检查 follower/leader 的关节与夹爪四路
  CAN 数据流、external/wrist 两路相机，以及它们的时间戳是否足够新。
  不会使能机械臂、不会改 CAN、不会写数据集。

选项：
  --can <名称>        CAN 接口，默认取 PIPER_CAN（当前：$PIPER_CAN）
  --duration <秒>     probe 时长，默认 3；必须为正数
  --preview           额外打开预览窗口（external 左、wrist 右）
  --offline           只跑离线契约用例，不接触真机
  -h, --help          显示本帮助并退出

环境变量 / 配置：
  相机路径、宽高、相机帧率来自 configs/cameras.toml（必须先复制示例并填写）；
  数据集采样率来自 PIPER_FPS（当前：$PIPER_FPS）。
$(env_help)

操作提示：
  启动后先按回车，然后在 probe 的几秒内“小幅带动主臂和夹爪”。
  主臂只有在被带动时才发控制帧；完全不动会让 action 数据流为 0 Hz，probe 判失败。

退出码：
  0  probe 成功（valid_snapshots > 0）
  2  probe 跑完但没有任何有效快照（看 CAN、机械臂上电/角色、相机占用）
  1  参数/配置/依赖问题（脚本在启动前就拒绝）

示例：
  scripts/check/probe.sh
  scripts/check/probe.sh --can can0 --duration 5 --preview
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
            [[ $# -ge 2 ]] || die "--can 需要一个接口名（例如 can0）" "用 scripts/check/probe.sh --help 查看用法"
            CAN="$2"
            shift 2
            ;;
        --can=*)
            CAN="${1#*=}"
            shift
            ;;
        --duration)
            [[ $# -ge 2 ]] || die "--duration 需要一个秒数（例如 3）" "用 scripts/check/probe.sh --help 查看用法"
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
            die "未知参数：$1" "用 scripts/check/probe.sh --help 查看用法"
            ;;
    esac
done

[[ -n "$CAN" ]] || die "CAN 接口名为空。" "用 --can can0 指定，或修改 configs/local.env 的 PIPER_CAN"
[[ "$DURATION" =~ ^[0-9]+([.][0-9]+)?$ ]] || die "probe 时长必须是非负数字，当前为：$DURATION" "示例：--duration 3"
awk -v value="$DURATION" 'BEGIN { exit !(value > 0) }' || die "probe 时长必须大于 0，当前为：$DURATION" "示例：--duration 3"
[[ "$PIPER_FPS" =~ ^[1-9][0-9]*$ ]] || die "PIPER_FPS 必须是正整数，当前为：$PIPER_FPS" "修改 configs/local.env 的 PIPER_FPS（常规 10）"

need_uv
need_venv
need_cmd piper-collect

say "运行冒烟层离线用例：tests/test_02_offline_pipeline.py tests/test_04_probe_contract.py"
run_pytest -q tests/test_02_offline_pipeline.py tests/test_04_probe_contract.py \
    || die "冒烟层离线用例未通过" "先修同步规则，再上真机；不要改测试迁就实现。"
if ((OFFLINE == 1)); then
    say "离线用例通过（--offline：未接触真机）。"
    exit 0
fi

# 相机路径/宽高/帧率由 scripts/lib.sh 的 read_cameras() 解析：
# 内部是内联的 `uv run python - <<'PY'` + tomllib，失败会给可执行的提示。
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

printf '\n请注意：\n'
printf '  1. 两个相机不要被其它程序占用（例如 ffplay / 相机预览 / 上一次 record）。\n'
printf '  2. 回车后请立刻小幅带动主臂和夹爪 1 秒，让 leader 持续发出控制帧。\n'
printf '  3. probe 期间不要大幅移动，保持工作区安全。\n\n'
if ! read -r -p "准备好了请按回车开始 ${DURATION}s probe（Ctrl+C 取消）..." _; then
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
    say "probe 通过。下一步：scripts/run/record.sh --task \"$PIPER_TASK\" --episodes 3"
else
    printf '\n[错误] probe 失败，退出码 %s。\n' "$status" >&2
    printf '       下一步排查：\n' >&2
    printf '       1) CAN：ip -details link show %s（应为 UP、bitrate 1000000）\n' "$CAN" >&2
    printf '       2) 机械臂：follower 先上电、leader 后上电，且已配置成硬件主从角色\n' >&2
    printf '       3) 相机占用：fuser -v %s %s\n' "$CAM_EXT" "$CAM_WRI" >&2
    printf '       4) 相机节点：ls -l /dev/v4l/by-id/ 与 v4l2-ctl -d /dev/videoN --list-formats-ext\n' >&2
    printf '       5) 带动主臂和夹爪后再跑：scripts/check/probe.sh --duration 5\n' >&2
fi

exit "$status"
