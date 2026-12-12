#!/usr/bin/env bash
# docs: docs/命令参考/run-pose.md
# 姿态操作入口：读当前位姿并对偏差判据，或失能/保持/低速步进到目标位姿。
# 设计：--show 只读；动作类必须显式指定动作词，--goto 逐步插值并带卡死检测。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/pose.sh [动作] [选项]

动作（四选一，默认 --show）：
  --show        只读：打印当前位姿；给了目标就同时打印偏差并按容差判定
  --goto        低速步进到目标位姿（会动，需终端确认）
  --release     失能，臂变软（会塌，先托住）
  --hold        以当前位姿为目标重新使能

选项：
  --target <7 个数>      "82.6,89.5,-67.5,4.9,63.5,14.8,61.4"（6 关节度 + 夹爪 mm）
  --from-dataset <目录>  从数据集 episode 首帧算目标位姿
  --episodes <列表>      参与平均的 episode，逗号分隔；默认全部
  --tol <度>             --show 的容差，默认 15
  --step-deg <度>        --goto 每步步长，默认 1.0
  --period-ms <毫秒>     --goto 每步间隔，默认 100
  --speed <百分比>       --goto/--hold 的固件速度，默认 10
  --can <名称>           CAN 接口，默认 $PIPER_CAN
  --dry-run              只打印 --goto 的计划，不动臂
  --yes                  跳过终端确认（脚本里用）
  -h, --help             显示本帮助并退出

完整说明：docs/命令参考/run-pose.md
EOF
}

ARGS=()
while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --show | --goto | --release | --hold | --dry-run | --yes)
            ARGS+=("$1")
            shift
            ;;
        --can | --target | --from-dataset | --episodes | --tol | --step-deg | --period-ms | --speed)
            [[ $# -ge 2 ]] || die "$1 需要一个值"
            ARGS+=("$1" "$2")
            shift 2
            ;;
        --can=* | --target=* | --from-dataset=* | --episodes=* | --tol=* | --step-deg=* | \
            --period-ms=* | --speed=*)
            ARGS+=("$1")
            shift
            ;;
        *)
            die "未知参数：$1"
            ;;
    esac
done

need_uv
need_venv

uv run --no-sync python "$REPO/scripts/lib/pose.py" --can "$PIPER_CAN" "${ARGS[@]}"
