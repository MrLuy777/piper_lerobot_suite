#!/usr/bin/env bash
# docs: docs/命令参考/run-record.md
# 采集示范数据：按 --task/--goal-region/--layout-id 生成数据集根、repo-id 与 goal-sequence，确认后调用 piper-collect record。
# 设计：只读采集（不使能、不回零）；路径自动递增，绝不复用已存在的数据集根。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/record.sh [选项]

选项：
  --task <短名>         目录名/task 文本，默认 $PIPER_TASK
  --goal-region <区域>  left/center/right，默认 $PIPER_GOAL_REGION
  --layout-id <名称>    布局标识，默认 $PIPER_LAYOUT_ID
  --episodes <N>        采集集数，默认 $PIPER_EPISODES
  --seconds <秒>        每集时长，默认 $PIPER_EPISODE_SECONDS
  （默认值全部来自 configs/local.env，一般不用在命令行给）
  --can <名称>          CAN 接口，默认 $PIPER_CAN
  --dry-run             只打印采集计划，不打开相机、不创建数据集根
  --preview             采集时打开预览窗口
  -h, --help            显示本帮助并退出

完整说明：docs/命令参考/run-record.md
EOF
}

TASK="$PIPER_TASK"
EPISODES="${PIPER_EPISODES:-3}"
SECONDS_PER_EPISODE="$PIPER_EPISODE_SECONDS"
GOAL_REGION="$PIPER_GOAL_REGION"
LAYOUT_ID="$PIPER_LAYOUT_ID"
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
        --goal-region)
            [[ $# -ge 2 ]] || die "--goal-region 需要一个区域值"
            GOAL_REGION="$2"
            shift 2
            ;;
        --goal-region=*)
            GOAL_REGION="${1#*=}"
            shift
            ;;
        --layout-id)
            [[ $# -ge 2 ]] || die "--layout-id 需要一个值"
            LAYOUT_ID="$2"
            shift 2
            ;;
        --layout-id=*)
            LAYOUT_ID="${1#*=}"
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

# ── 任务文本与标注 ────────────────────────────────────────────────────────

[[ -n "$GOAL_REGION" ]] ||
    die "缺少目标区域：在 configs/local.env 写 PIPER_GOAL_REGION=left|center|right，或用 --goal-region"
GOAL_REGION="${GOAL_REGION//[[:space:]]/}"
case "$GOAL_REGION" in
    left | center | right) ;;
    *) die "不支持的 --goal-region：$GOAL_REGION（只接受 left / center / right）" ;;
esac

[[ -n "$LAYOUT_ID" ]] ||
    die "缺少布局标识：在 configs/local.env 写 PIPER_LAYOUT_ID，或用 --layout-id"

# 整批同一个区域，补齐成严格等于 --episodes 的序列。
GOALS=""
for ((index = 0; index < EPISODES; index++)); do
    ((index > 0)) && GOALS+=","
    GOALS+="$GOAL_REGION"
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

# 目录名 = <YYYYMMDD_HHMM>_<task>，不带 _s1；只有同一分钟内重复运行才追加 _s2、_s3，
# 这样 promote 的旧格式解析能认出任务名，不会把序号并进任务名。
ROOT="$PIPER_CAPTURES_DIR/${STAMP}_${TASK}"
COLLISION=1
while [[ -e "$ROOT" ]]; do
    COLLISION=$((COLLISION + 1))
    ROOT="$PIPER_CAPTURES_DIR/${STAMP}_${TASK}_s${COLLISION}"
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
    --task "$TASK"
    --external-camera "$CAM_EXT"
    --wrist-camera "$CAM_WRI"
    --width "$CAM_WIDTH"
    --height "$CAM_HEIGHT"
    --fps "$PIPER_FPS"
    --camera-fps "$CAM_FPS"
)
((DRY_RUN == 1)) && CMD+=(--dry-run)
((PREVIEW == 1)) && CMD+=(--preview)
CMD+=(--layout-id "$LAYOUT_ID")

echo
say "任务：$TASK（同时作为数据集 task 文本与目录名）"
say "集数：$EPISODES，每集 ${SECONDS_PER_EPISODE}s；采样率 ${PIPER_FPS}fps；CAN=$CAN"
say "目标区域：$GOAL_REGION（全批同一值）"
say "数据集根：$ROOT"
say "布局标识：$LAYOUT_ID"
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

if ((DRY_RUN == 1)); then
    say "dry-run：不需要批次确认。"
elif ! read -r -p "手打批次名 $TASK 确认（输入 n 取消）： " answer; then
    say "未读取到确认（输入已结束），已取消采集。"
    exit 0
else
    case "$answer" in
        "$TASK")
            ;;
        n | N | q | Q | quit | QUIT | no | NO)
            say "已取消，未启动采集。"
            exit 0
            ;;
        *)
            printf '[错误] 批次名不匹配（期望 %s，输入 %s），已取消采集。\n' "$TASK" "$answer" >&2
            exit 1
            ;;
    esac
fi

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
