#!/usr/bin/env bash
# scripts/run/train_smoke.sh —— 用极短步数在 CPU 上跑一次 ACT 训练，只验证数据/管线能走通。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/train_smoke.sh <数据集根> [选项]

作用：
  用 lerobot-train 在 CPU 上跑一个极短的 ACT smoke（默认 20 步）。
  只验证“数据能被读取、模型能前进一步、loss/日志能落盘”，
  不代表策略有效，也不能用来评价抓取成功率。

参数：
  <数据集根>            必填；通常就是 scripts/check/dataset.sh 校验通过的那个 root；相对路径按仓库根解析
  --steps <N>           smoke 步数，默认 20；必须是正整数
  --device <设备>       训练设备，默认 cpu；没有 CUDA 时不要改成 cuda
  --repo-id <id>        数据集 repo id，默认 local/smoke_<数据集目录名>
                        只用于 --dataset.repo_id，不会上传
  --output-dir <目录>   输出目录，默认 <PIPER_CAPTURES_DIR>/train_smoke_<YYYYmmdd_HHMMSS>
  -h, --help            显示本帮助并退出

内部实际执行：
  uv run --no-sync lerobot-train
    --dataset.repo_id=<repo-id> --dataset.root=<数据集根>
    --policy.type=act --policy.device=<设备> --policy.repo_id=local/smoke
    --policy.push_to_hub=false --output_dir=<输出目录>
    --steps=<N> --batch_size=2 --num_workers=0
    --save_checkpoint=false --wandb.enable=false
  注意：训练命令没有 --dataset.push_to_hub 这个参数，本脚本不会传它。

$(env_help)

退出码：
  0  20 步 smoke 完成
  1  参数/路径/依赖问题（脚本在启动前拒绝）
  其它  lerobot-train 的原始退出码，原样透传

示例：
  scripts/run/train_smoke.sh captures/20261210_1530_pickcube_s1
  scripts/run/train_smoke.sh captures/20261210_1530_pickcube_s1 --steps 5 --device cpu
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
            [[ $# -ge 2 ]] || die "--steps 需要一个正整数" "示例：--steps 20"
            STEPS="$2"
            shift 2
            ;;
        --steps=*)
            STEPS="${1#*=}"
            shift
            ;;
        --device)
            [[ $# -ge 2 ]] || die "--device 需要一个设备名" "示例：--device cpu"
            DEVICE="$2"
            shift 2
            ;;
        --device=*)
            DEVICE="${1#*=}"
            shift
            ;;
        --repo-id)
            [[ $# -ge 2 ]] || die "--repo-id 需要一个值" "示例：--repo-id local/smoke_pickcube"
            REPO_ID="$2"
            shift 2
            ;;
        --repo-id=*)
            REPO_ID="${1#*=}"
            shift
            ;;
        --output-dir)
            [[ $# -ge 2 ]] || die "--output-dir 需要一个目录" "示例：--output-dir captures/train_smoke_demo"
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
            die "未知参数：$1" "用 scripts/run/train_smoke.sh --help 查看用法"
            ;;
        *)
            [[ -z "$DATASET_ROOT" ]] || die "只能指定一个数据集根，多余参数：$1" "用 scripts/run/train_smoke.sh --help 查看用法"
            DATASET_ROOT="$1"
            shift
            ;;
    esac
done

if [[ -z "$DATASET_ROOT" && $# -gt 0 ]]; then
    DATASET_ROOT="$1"
    shift
fi

[[ -n "$DATASET_ROOT" ]] || die "缺少必填参数：<数据集根>" "先运行 scripts/check/dataset.sh <root> 校验，再用同一个 root 训练。" "示例：scripts/run/train_smoke.sh captures/20261210_1530_pickcube_s1"
# 相对路径按仓库根解析（脚本可在任意目录执行，不依赖当前 cwd）。
[[ "$DATASET_ROOT" == /* ]] || DATASET_ROOT="$REPO/${DATASET_ROOT#./}"
[[ $# -eq 0 ]] || die "多余参数：$*" "用 scripts/run/train_smoke.sh --help 查看用法"
[[ -d "$DATASET_ROOT" ]] || die "数据集根不存在或不是目录：$DATASET_ROOT" "确认路径正确；已有采集可用：ls -1 \"$PIPER_CAPTURES_DIR\""
[[ -d "$DATASET_ROOT/meta" ]] || die "看起来不是 LeRobot 数据集根（缺少 meta/）：$DATASET_ROOT" "先运行 scripts/check/dataset.sh \"$DATASET_ROOT\"，确认它是由 scripts/run/record.sh 生成的。"
[[ "$STEPS" =~ ^[1-9][0-9]*$ ]] || die "--steps 必须是正整数，当前为：$STEPS" "示例：--steps 20"
[[ -n "$DEVICE" ]] || die "--device 不能为空。" "示例：--device cpu"

need_uv
need_venv
# lerobot-train 由 lerobot 安装到 .venv/bin；缺失说明环境没 sync 完整。
[[ -x "$REPO/.venv/bin/lerobot-train" ]] ||
    die "未找到 lerobot-train（$REPO/.venv/bin/lerobot-train）。" "请在仓库根运行：uv sync" "若仍缺失，检查 pyproject.toml 是否包含 lerobot==0.4.4。"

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
# 相对输出目录也按仓库根解析，避免脚本在别的 cwd 下执行时落错位置。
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
printf '注意：这是 smoke，只验证数据读取与训练管线，不代表策略有效。\n'
printf '      默认 CPU、%s 步；想更短可加 --steps 5。\n\n' "$STEPS"
say "将执行："
printf '  '
printf '%q ' "${CMD[@]}"
printf '\n\n'

mkdir -p "$OUTPUT_DIR" ||
    die "无法创建输出目录：$OUTPUT_DIR" "检查目录权限，或改用 --output-dir 指定可写目录。"

set +e
"${CMD[@]}"
status=$?
set -e

echo
if ((status == 0)); then
    say "smoke 完成：输出在 $OUTPUT_DIR"
    say "这只证明管线能跑通；策略效果请另外做完整训练与实机评测。"
else
    printf '[错误] smoke 失败，退出码 %s。\n' "$status" >&2
    printf '       先确认数据集已通过校验：scripts/check/dataset.sh %q --expect-episodes <N>\n' "$DATASET_ROOT" >&2
    printf '       若提示缺少模块/命令：在仓库根运行 uv sync 后重试。\n' >&2
    printf '       若显存/内存不足：保持 --device cpu 并降低 --steps、--batch_size（脚本内 batch_size=2 固定）。\n' >&2
fi

exit "$status"
