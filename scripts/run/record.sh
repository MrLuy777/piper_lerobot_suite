#!/usr/bin/env bash
# docs: docs/命令参考/run-record.md
# 采集示范数据：按 tasks.yaml 生成数据集根、repo-id 与 goal-sequence，确认后调用 piper-collect record。
# 设计：只读采集（不使能、不回零）；路径自动递增，绝不复用已存在的数据集根。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/record.sh [选项]

选项：
  --task <名称>         任务键，默认 $PIPER_TASK
  --episodes <N>        采集集数，默认 3
  --seconds <秒>        每集时长，默认 $PIPER_EPISODE_SECONDS
  --region-list <列表>  逗号分隔的目标区域，默认取 tasks.yaml
  --can <名称>          CAN 接口，默认 $PIPER_CAN
  --dry-run             只打印采集计划，不打开相机、不创建数据集根
  --preview             采集时打开预览窗口
  -h, --help            显示本帮助并退出

完整说明：docs/命令参考/run-record.md
EOF
}

TASK="$PIPER_TASK"
EPISODES=3
SECONDS_PER_EPISODE="$PIPER_EPISODE_SECONDS"
REGION_LIST=""
CAN="$PIPER_CAN"
DRY_RUN=0
PREVIEW=0

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --task)
            [[ $# -ge 2 ]] || die "--task 需要一个任务名"
            TASK="$2"
            shift 2
            ;;
        --task=*)
            TASK="${1#*=}"
            shift
            ;;
        --episodes)
            [[ $# -ge 2 ]] || die "--episodes 需要一个正整数"
            EPISODES="$2"
            shift 2
            ;;
        --episodes=*)
            EPISODES="${1#*=}"
            shift
            ;;
        --seconds)
            [[ $# -ge 2 ]] || die "--seconds 需要一个秒数"
            SECONDS_PER_EPISODE="$2"
            shift 2
            ;;
        --seconds=*)
            SECONDS_PER_EPISODE="${1#*=}"
            shift
            ;;
        --region-list)
            [[ $# -ge 2 ]] || die "--region-list 需要一个逗号分隔的列表"
            REGION_LIST="$2"
            shift 2
            ;;
        --region-list=*)
            REGION_LIST="${1#*=}"
            shift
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
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        --preview)
            PREVIEW=1
            shift
            ;;
        *)
            die "未知参数：$1"
            ;;
    esac
done

# ── 参数校验 ───────────────────────────────────────────────────────────────

[[ -n "$TASK" ]] || die "任务名为空"
[[ "$TASK" =~ ^[A-Za-z0-9_.-]+$ ]] || die "任务名只能包含字母、数字、下划线、点和连字符：$TASK"
[[ "$EPISODES" =~ ^[1-9][0-9]*$ ]] || die "--episodes 必须是正整数，当前为：$EPISODES"
[[ "$SECONDS_PER_EPISODE" =~ ^[0-9]+([.][0-9]+)?$ ]] ||
    die "--seconds 必须是非负数字，当前为：$SECONDS_PER_EPISODE"
awk -v value="$SECONDS_PER_EPISODE" 'BEGIN { exit !(value > 0) }' ||
    die "--seconds 必须大于 0，当前为：$SECONDS_PER_EPISODE"
[[ -n "$CAN" ]] || die "CAN 接口名为空"
[[ "$PIPER_FPS" =~ ^[1-9][0-9]*$ ]] || die "PIPER_FPS 必须是正整数，当前为：$PIPER_FPS"

need_uv
need_venv
need_cmd piper-collect

# ── 任务定义与 region ──────────────────────────────────────────────────────

read_task "$TASK"
TASK_LABEL="${TASK_DESCRIPTION:-$TASK}"

if [[ -n "$TASK_EPISODE_SECONDS" ]] &&
    ! awk -v actual="$SECONDS_PER_EPISODE" -v suggested="$TASK_EPISODE_SECONDS" 'BEGIN { exit !(actual == suggested) }'; then
    say "提示：tasks.yaml 对 $TASK 的建议时长是 ${TASK_EPISODE_SECONDS}s，本次按 ${SECONDS_PER_EPISODE}s 录制。"
fi

REGION_SOURCE="tasks.yaml"
if [[ -z "$REGION_LIST" ]]; then
    REGION_LIST="$TASK_REGIONS_CSV"
else
    REGION_SOURCE="--region-list"
fi

IFS=',' read -r -a RAW_REGIONS <<<"$REGION_LIST"
REGIONS=()
for region in "${RAW_REGIONS[@]}"; do
    region="${region//[[:space:]]/}"
    [[ -n "$region" ]] || die "region 列表中有空项：$REGION_LIST"
    case "$region" in
        left | center | right) ;;
        *) die "不支持的 region：$region（只接受 left / center / right）" ;;
    esac
    REGIONS+=("$region")
done
((${#REGIONS[@]} > 0)) || die "region 列表为空"

# 循环补齐成严格等于 --episodes 的序列。
GOALS=""
for ((index = 0; index < EPISODES; index++)); do
    goal="${REGIONS[$((index % ${#REGIONS[@]}))]}"
    ((index > 0)) && GOALS+=","
    GOALS+="$goal"
done

# ── 相机、路径与 repo-id ───────────────────────────────────────────────────

if ((DRY_RUN == 1)); then
    read_cameras --allow-missing
else
    read_cameras
fi

DATE_TAG=$(date +%Y%m%d)
STAMP=$(date +%Y%m%d_%H%M)
REPO_ID="local/${TASK}_${DATE_TAG}"

RUN_SEQ=1
ROOT="$PIPER_CAPTURES_DIR/${STAMP}_${TASK}_s${RUN_SEQ}"
while [[ -e "$ROOT" ]]; do
    RUN_SEQ=$((RUN_SEQ + 1))
    ROOT="$PIPER_CAPTURES_DIR/${STAMP}_${TASK}_s${RUN_SEQ}"
done

# ── 组装命令 ───────────────────────────────────────────────────────────────

CMD=(
    uv run --no-sync piper-collect record
    --can "$CAN"
    --root "$ROOT"
    --repo-id "$REPO_ID"
    --episodes "$EPISODES"
    --episode-seconds "$SECONDS_PER_EPISODE"
    --goal-sequence "$GOALS"
    --task "$TASK_LABEL"
    --external-camera "$CAM_EXT"
    --wrist-camera "$CAM_WRI"
    --width "$CAM_WIDTH"
    --height "$CAM_HEIGHT"
    --fps "$PIPER_FPS"
    --camera-fps "$CAM_FPS"
)
((DRY_RUN == 1)) && CMD+=(--dry-run)
((PREVIEW == 1)) && CMD+=(--preview)

echo
say "任务：$TASK（$TASK_DESCRIPTION）"
say "集数：$EPISODES，每集 ${SECONDS_PER_EPISODE}s；采样率 ${PIPER_FPS}fps；CAN=$CAN"
say "目标序列：$GOALS（来源：$REGION_SOURCE）"
say "数据集根：$ROOT"
say "repo-id：$REPO_ID"
((DRY_RUN == 1)) && say "模式：dry-run（不打开相机、不创建数据集根）"
((PREVIEW == 1)) && say "预览：开启（会独占两路相机）"

echo
say "将要执行的完整命令："
printf '  '
printf '%q ' "${CMD[@]}"
printf '\n\n'

printf '采集约束：\n'
printf '  - 每集开始前先小幅带动主臂和夹爪，让 leader 产生控制帧。\n'
printf '  - 录制中 [s]ave / [r]edo / [q]uit；只有 s 会写入数据集。\n'
printf '  - Ctrl+C 丢弃当前集；数据集根创建后不要复用。\n\n'

if ! read -r -p "确认执行以上命令？直接回车执行，输入 n 取消： " answer; then
    say "未读取到确认（输入已结束），已取消采集。"
    exit 0
fi
case "${answer,,}" in
    n | no | q | quit)
        say "已取消，未启动采集。"
        exit 0
        ;;
esac

if ((DRY_RUN == 0)); then
    mkdir -p "$PIPER_CAPTURES_DIR" || die "无法创建采集暂存目录：$PIPER_CAPTURES_DIR"
fi

echo
say "启动采集…"
set +e
"${CMD[@]}"
status=$?
set -e

echo
if ((DRY_RUN == 1)); then
    if ((status == 0)); then
        say "dry-run 完成：未创建数据集。"
    else
        printf '[错误] dry-run 失败，退出码 %s\n' "$status" >&2
    fi
else
    if ((status == 0)); then
        say "采集完成：$EPISODES 集已写入 $ROOT"
    else
        printf '[提示] 采集提前结束，退出码 %s；已保存的集数可能少于 %s。\n' "$status" "$EPISODES" >&2
    fi
fi

exit "$status"
