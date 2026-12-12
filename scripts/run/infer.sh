#!/usr/bin/env bash
# docs: docs/命令参考/run-infer.md
# 实机推理入口：影子只记录、--execute 才下发；取状态与双相机，按 checkpoint 的策略循环。
# 设计：影子与闭环同一入口，安全逻辑（先发位姿再使能、包络限幅、超时停发）只在 lib/infer.py 一份。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/infer.sh --checkpoint <pretrained_model> [选项]

必填：
  --checkpoint <路径>     .../checkpoints/<step>/pretrained_model

选项：
  --plan                  只校验契约与包络，不碰 CAN、不碰相机
  --execute               闭环下发；不加为影子（一帧控制帧都不写）
  --dataset <目录>         包络来源；默认从 checkpoint 的 train_config.json 推
  --fps <Hz>              控制频率，默认 30（数据集 fps）
  --seconds <秒>           每集时长，默认 20；0 = 不限
  --episodes <N>           集数，默认 1
  --n-action-steps <N>     每多少步重规划一次，默认 chunk_size（ACT 原仓口径）
  --device auto|cpu|cuda   默认 auto
  --action-stream overlap|idle   影子期动作流填法，默认 overlap
  --label success|fail     本集结果；不给就在终端问
  --no-label               不判本集结果
  --record                 每集存 external|wrist 拼接 mp4
  --seed <N>               默认 1000
  --can <名称>             CAN 接口，默认 $PIPER_CAN
  --run-dir <目录>         指定运行目录；默认 captures/<时间戳>_infer_<模式>_<步数>
  --speed <百分比>         固件速度，默认 50
  --no-gripper             闭环时全程不动夹爪
  --yes                    跳过 ROLLOUT 确认（脚本里用）
  -h, --help               显示本帮助并退出

完整说明：docs/命令参考/run-infer.md
EOF
}

VALUE_OPTS="--dataset --fps --seconds --episodes --n-action-steps --device --action-stream
 --label --seed --can --run-dir --speed --state-timeout --camera-timeout --joint-step
 --gripper-step --max-clip-streak --predict-limit-ms --gripper-effort --gripper-interval
 --gripper-deadband"

ARGS=()
PLAN=0
CHECKPOINT=""

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --plan | --execute | --yes | --record | --no-gripper | --no-label)
            [[ "$1" == "--plan" ]] && PLAN=1
            ARGS+=("$1")
            shift
            ;;
        --checkpoint)
            [[ $# -ge 2 ]] || die "--checkpoint 需要一个路径"
            CHECKPOINT="$2"
            ARGS+=("$1" "$2")
            shift 2
            ;;
        --checkpoint=*)
            CHECKPOINT="${1#*=}"
            ARGS+=("$1")
            shift
            ;;
        --*=*)
            key="${1%%=*}"
            if [[ " $VALUE_OPTS " == *" $key "* ]]; then
                ARGS+=("$1")
                shift
            else
                die "未知参数：$1"
            fi
            ;;
        *)
            if [[ " $VALUE_OPTS " == *" $1 "* ]]; then
                [[ $# -ge 2 ]] || die "$1 需要一个值"
                ARGS+=("$1" "$2")
                shift 2
            else
                die "未知参数：$1"
            fi
            ;;
    esac
done

[[ -n "$CHECKPOINT" ]] || die "需要 --checkpoint <.../pretrained_model>"

# 计划模式不打开设备：相机配置能读就读，读不到也不拦
if ((PLAN)); then
    if [[ -f "$REPO/configs/cameras.toml" ]]; then
        read_cameras --allow-missing
    fi
else
    read_cameras
fi
if [[ -n "${CAM_EXT:-}" ]]; then
    ARGS+=(--external-camera "$CAM_EXT" --wrist-camera "$CAM_WRI"
        --width "$CAM_WIDTH" --height "$CAM_HEIGHT" --camera-fps "$CAM_FPS")
fi

need_uv
need_venv

if ((PLAN)); then
    say "模式：plan（只校验契约与包络）"
fi
say "checkpoint：$CHECKPOINT"

uv run --no-sync python "$REPO/scripts/lib/infer.py" \
    --can "$PIPER_CAN" --captures-dir "$PIPER_CAPTURES_DIR" "${ARGS[@]}"
