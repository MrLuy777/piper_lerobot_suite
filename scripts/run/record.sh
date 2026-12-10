#!/usr/bin/env bash
# scripts/run/record.sh —— 采集示范数据：自动生成 root / repo-id / goal-sequence 并确认后执行。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/record.sh [选项]

作用：
  按 configs/tasks.yaml 解析任务与 region，自动生成数据集根、repo-id 和
  goal-sequence，打印完整命令并等待你确认后，调用 piper-collect record 采集。
  每集开始前请先小幅带动主臂和夹爪，让 leader 持续发出控制帧。

选项：
  --task <名称>          tasks.yaml 中的任务键，默认取 PIPER_TASK（当前：$PIPER_TASK）
                         数据集 task 标签取该任务的 description（缺省用键名）
  --episodes <N>         采集集数，默认 3；必须是正整数
  --seconds <秒>         每集固定录制时长，默认取 PIPER_EPISODE_SECONDS（当前：$PIPER_EPISODE_SECONDS）
  --region-list <列表>   逗号分隔的目标区域，默认取 tasks.yaml 的 regions
                         条目不足 --episodes 时循环补齐；当前采集器只接受 left/center/right
  --can <名称>           CAN 接口，默认取 PIPER_CAN（当前：$PIPER_CAN）
  --dry-run              只让采集器打印解析后的采集计划：不打开相机、不创建数据集根
                         （脚本仍校验 cameras.toml 字段；设备节点暂不在时只警告，并照常确认命令）
  --preview              采集时打开 external/wrist 预览窗口（会独占两路相机）
  -h, --help             显示本帮助并退出

自动生成的路径：
  数据集根：<PIPER_CAPTURES_DIR>/<YYYYMMDD_HHMM>_<task>_s1
            若同名已存在则自动递增为 _s2、_s3…（--root 不能已存在）
  repo-id： local/<task>_<YYYYMMDD>
  goals：   由 region 列表循环补齐，条目数严格等于 --episodes

$(env_help)

退出码：
  0  采满 --episodes 集；或 --dry-run 成功；或用户取消（未启动）
  3  采集提前结束，保存集数少于 --episodes
  1  参数/配置/依赖问题（脚本在启动前拒绝）
  其它  piper-collect 的原始退出码，原样透传

示例：
  scripts/run/record.sh --task pickcube --episodes 3
  scripts/run/record.sh --episodes 10 --seconds 30 --preview
  scripts/run/record.sh --task pickcube --episodes 2 --region-list left,right --dry-run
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
            [[ $# -ge 2 ]] || die "--task 需要一个任务名" "用 scripts/run/record.sh --help 查看用法"
            TASK="$2"
            shift 2
            ;;
        --task=*)
            TASK="${1#*=}"
            shift
            ;;
        --episodes)
            [[ $# -ge 2 ]] || die "--episodes 需要一个正整数" "用 scripts/run/record.sh --help 查看用法"
            EPISODES="$2"
            shift 2
            ;;
        --episodes=*)
            EPISODES="${1#*=}"
            shift
            ;;
        --seconds)
            [[ $# -ge 2 ]] || die "--seconds 需要一个秒数" "用 scripts/run/record.sh --help 查看用法"
            SECONDS_PER_EPISODE="$2"
            shift 2
            ;;
        --seconds=*)
            SECONDS_PER_EPISODE="${1#*=}"
            shift
            ;;
        --region-list)
            [[ $# -ge 2 ]] || die "--region-list 需要一个逗号分隔的列表" "示例：--region-list left,center,right"
            REGION_LIST="$2"
            shift 2
            ;;
        --region-list=*)
            REGION_LIST="${1#*=}"
            shift
            ;;
        --can)
            [[ $# -ge 2 ]] || die "--can 需要一个接口名" "示例：--can can0"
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
            die "未知参数：$1" "用 scripts/run/record.sh --help 查看用法"
            ;;
    esac
done

# ── 参数校验 ───────────────────────────────────────────────────────────────

[[ -n "$TASK" ]] || die "任务名为空。" "用 --task pickcube 指定，或修改 configs/local.env 的 PIPER_TASK"
[[ "$TASK" =~ ^[A-Za-z0-9_.-]+$ ]] ||
    die "任务名只能包含字母、数字、下划线、点和连字符，当前为：$TASK" "任务键定义在 configs/tasks.yaml"
[[ "$EPISODES" =~ ^[1-9][0-9]*$ ]] || die "--episodes 必须是正整数，当前为：$EPISODES" "示例：--episodes 3"
[[ "$SECONDS_PER_EPISODE" =~ ^[0-9]+([.][0-9]+)?$ ]] ||
    die "--seconds 必须是非负数字，当前为：$SECONDS_PER_EPISODE" "示例：--seconds 20"
awk -v value="$SECONDS_PER_EPISODE" 'BEGIN { exit !(value > 0) }' ||
    die "--seconds 必须大于 0，当前为：$SECONDS_PER_EPISODE" "示例：--seconds 20"
[[ -n "$CAN" ]] || die "CAN 接口名为空。" "用 --can can0 指定，或修改 configs/local.env 的 PIPER_CAN"
[[ "$PIPER_FPS" =~ ^[1-9][0-9]*$ ]] || die "PIPER_FPS 必须是正整数，当前为：$PIPER_FPS" "修改 configs/local.env 的 PIPER_FPS（常规 10）"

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
    [[ -n "$region" ]] || die "region 列表中有空项：$REGION_LIST" "示例：--region-list left,center,right"
    case "$region" in
        left | center | right) ;;
        *)
            die "不支持的 region：$region" "piper-collect 当前只接受 left / center / right" "可用值示例：--region-list left,center,right"
            ;;
    esac
    REGIONS+=("$region")
done
((${#REGIONS[@]} > 0)) || die "region 列表为空。" "在 configs/tasks.yaml 填 regions，或用 --region-list left,center,right"

# 循环补齐成严格等于 --episodes 的序列。
GOALS=""
for ((index = 0; index < EPISODES; index++)); do
    goal="${REGIONS[$((index % ${#REGIONS[@]}))]}"
    ((index > 0)) && GOALS+=","
    GOALS+="$goal"
done

# ── 自动生成 root 与 repo-id ───────────────────────────────────────────────

# 相机路径/宽高/帧率由 scripts/lib.sh 的 read_cameras() 解析：
# 内部是内联的 `uv run python - <<'PY'` + tomllib。
# dry-run 不打开相机，设备节点暂时不在也允许先把命令打印出来。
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
((DRY_RUN == 1)) && say "模式：dry-run（不打开相机、不创建数据集根，仅打印采集计划）"
((PREVIEW == 1)) && say "预览：开启（会独占两路相机，其它预览程序必须先关闭）"

echo
say "将要执行的完整命令："
printf '  '
printf '%q ' "${CMD[@]}"
printf '\n\n'

printf '采集约束：\n'
printf '  - 每集开始前，先小幅带动主臂和夹爪，让 leader 产生控制帧；再按回车开始录制。\n'
printf '  - 录制中 [s]ave / [r]edo / [q]uit；只有 s 才会写入数据集。\n'
printf '  - Ctrl+C 会丢弃当前集；数据集根创建后不要复用到下一次采集。\n\n'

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
    mkdir -p "$PIPER_CAPTURES_DIR" ||
        die "无法创建采集暂存目录：$PIPER_CAPTURES_DIR" "检查目录权限，或修改 configs/local.env 的 PIPER_CAPTURES_DIR。"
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
        say "dry-run 完成：未创建数据集。确认路径和参数无误后，去掉 --dry-run 重跑。"
    else
        printf '[错误] dry-run 失败，退出码 %s。先修正上面的报错再重跑。\n' "$status" >&2
    fi
else
    if ((status == 0)); then
        say "采集完成：$EPISODES 集已写入 $ROOT"
    else
        printf '[提示] 采集提前结束，退出码 %s；已保存的集数可能少于 %s。\n' "$status" "$EPISODES" >&2
        printf '       需要补采时重新运行 scripts/run/record.sh（会自动使用新的 s序号，不会覆盖本目录）。\n' >&2
    fi
    printf '下一步校验：scripts/check/dataset.sh %q --expect-episodes %s\n' "$ROOT" "$EPISODES"
    printf '验收后归档：scripts/run/promote.sh %q --expect-episodes %s\n' "$ROOT" "$EPISODES"
fi

exit "$status"
