#!/usr/bin/env bash
# docs: docs/命令参考/run-train-smoke.md
# 训练烟测：用 lerobot-train 在 CPU 上跑极短 ACT（默认 20 步），验证数据能读、模型能前进。
# 设计：只证明管线可跑通，不评价策略效果；输出目录自动递增，不覆盖已有产物。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/train_smoke.sh <数据集根> [选项]

选项：
  --steps <N>           smoke 步数，默认 20
  --device <设备>       训练设备，默认 cpu
  --repo-id <id>        数据集 repo id，默认 local/smoke_<数据集目录名>
  --output-dir <目录>   输出目录，默认 captures/train_smoke_<时间戳>
  -h, --help            显示本帮助并退出

完整说明：docs/命令参考/run-train-smoke.md
EOF
}

DATASET_ROOT=""
STEPS=20
DEVICE="cpu"
REPO_ID=""
OUTPUT_DIR=""

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --steps)
            [[ $# -ge 2 ]] || die "--steps 需要一个正整数"
            STEPS="$2"
            shift 2
            ;;
        --steps=*)
            STEPS="${1#*=}"
            shift
            ;;
        --device)
            [[ $# -ge 2 ]] || die "--device 需要一个设备名"
            DEVICE="$2"
            shift 2
            ;;
        --device=*)
            DEVICE="${1#*=}"
            shift
            ;;
        --repo-id)
            [[ $# -ge 2 ]] || die "--repo-id 需要一个值"
            REPO_ID="$2"
            shift 2
            ;;
        --repo-id=*)
            REPO_ID="${1#*=}"
            shift
            ;;
        --output-dir)
            [[ $# -ge 2 ]] || die "--output-dir 需要一个目录"
            OUTPUT_DIR="$2"
            shift 2
            ;;
        --output-dir=*)
            OUTPUT_DIR="${1#*=}"
            shift
            ;;
        --)
            shift
            break
            ;;
        -*)
            die "未知参数：$1"
            ;;
        *)
            [[ -z "$DATASET_ROOT" ]] || die "只能指定一个数据集根，多余参数：$1"
            DATASET_ROOT="$1"
            shift
            ;;
    esac
done

if [[ -z "$DATASET_ROOT" && $# -gt 0 ]]; then
    DATASET_ROOT="$1"
    shift
fi

[[ -n "$DATASET_ROOT" ]] || die "缺少必填参数：<数据集根>"
[[ "$DATASET_ROOT" == /* ]] || DATASET_ROOT="$REPO/${DATASET_ROOT#./}"
[[ $# -eq 0 ]] || die "多余参数：$*"
[[ -d "$DATASET_ROOT" ]] || die "数据集根不存在或不是目录：$DATASET_ROOT"
[[ -d "$DATASET_ROOT/meta" ]] || die "不是 LeRobot 数据集根（缺少 meta/）：$DATASET_ROOT"
[[ "$STEPS" =~ ^[1-9][0-9]*$ ]] || die "--steps 必须是正整数，当前为：$STEPS"
[[ -n "$DEVICE" ]] || die "--device 不能为空"

need_uv
need_venv
[[ -x "$REPO/.venv/bin/lerobot-train" ]] || die "未找到 lerobot-train（$REPO/.venv/bin/lerobot-train）"

if [[ -z "$REPO_ID" ]]; then
    DATASET_NAME="$(basename "$DATASET_ROOT")"
    SAFE_NAME="${DATASET_NAME//[^A-Za-z0-9_.-]/_}"
    [[ -n "$SAFE_NAME" ]] || SAFE_NAME="dataset"
    REPO_ID="local/smoke_${SAFE_NAME}"
fi

if [[ -z "$OUTPUT_DIR" ]]; then
    STAMP=$(date +%Y%m%d_%H%M%S)
    OUTPUT_DIR="$PIPER_CAPTURES_DIR/train_smoke_${STAMP}"
    SEQUENCE=1
    while [[ -e "$OUTPUT_DIR" ]]; do
        SEQUENCE=$((SEQUENCE + 1))
        OUTPUT_DIR="$PIPER_CAPTURES_DIR/train_smoke_${STAMP}_${SEQUENCE}"
    done
fi
[[ "$OUTPUT_DIR" == /* ]] || OUTPUT_DIR="$REPO/${OUTPUT_DIR#./}"

CMD=(
    uv run --no-sync lerobot-train
    "--dataset.repo_id=$REPO_ID"
    "--dataset.root=$DATASET_ROOT"
    --policy.type=act
    "--policy.device=$DEVICE"
    --policy.repo_id=local/smoke
    --policy.push_to_hub=false
    "--output_dir=$OUTPUT_DIR"
    "--steps=$STEPS"
    --batch_size=2
    --num_workers=0
    --save_checkpoint=false
    --wandb.enable=false
)

echo
printf '注意：smoke 只验证数据读取与训练管线，不代表策略有效（CPU、%s 步）。\n\n' "$STEPS"
say "将执行："
printf '  '
printf '%q ' "${CMD[@]}"
printf '\n\n'

mkdir -p "$OUTPUT_DIR" || die "无法创建输出目录：$OUTPUT_DIR"

set +e
"${CMD[@]}"
status=$?
set -e

echo
if ((status == 0)); then
    say "smoke 完成：输出在 $OUTPUT_DIR"
    say "这只证明管线能跑通；策略效果需另做完整训练与实机评测。"
else
    printf '[错误] smoke 失败，退出码 %s\n' "$status" >&2
fi

exit "$status"
