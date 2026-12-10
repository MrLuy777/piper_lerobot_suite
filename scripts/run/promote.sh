#!/usr/bin/env bash
# scripts/run/promote.sh —— 校验通过后，把数据集从暂存区归档到 PIPER_DATA_DIR。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/promote.sh <数据集根> [选项]

作用：
  把一次采集的产物从暂存区（默认 captures/）归档到 PIPER_DATA_DIR。
  归档前会先跑 scripts/check/dataset.sh（校验失败就拒绝移动），
  然后按 <PIPER_DATA_DIR>/<task>/<YYYYMMDD>_s<N> 落位，绝不覆盖已有目录。

  校验只定义在 check/dataset.sh 一处，本脚本调用它，不复制判定逻辑。

参数：
  <数据集根>              必填；run/record.sh 结束时打印的 root
  --expect-episodes <N>   传给校验器，集数不符即拒绝归档
  --task <名称>           覆盖从目录名推断的任务名
  --date <YYYYMMDD>       覆盖从目录名推断的日期
  --name <sN>             覆盖归档名（默认沿用采集时的 s序号）
  --dry-run               只校验并打印目标路径，不移动
  -h, --help              显示本帮助并退出

退出码：
  0  校验通过并归档（或 --dry-run 通过）
  1  参数/路径/目录已存在等前置问题
  2  校验未通过（issues 非空），未移动任何文件

示例：
  scripts/run/promote.sh captures/20261210_2030_pickcube_s1 --expect-episodes 3
  scripts/run/promote.sh captures/20261210_2030_pickcube_s1 --dry-run
EOF
}

ROOT=""
EXPECT=""
TASK=""
DATE=""
NAME=""
DRY=0

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --expect-episodes)
            [[ $# -ge 2 ]] || die "--expect-episodes 需要一个正整数" "用 scripts/run/promote.sh --help 查看用法"
            EXPECT="$2"
            shift 2
            ;;
        --expect-episodes=*)
            EXPECT="${1#*=}"
            shift
            ;;
        --task)
            [[ $# -ge 2 ]] || die "--task 需要一个任务名" "用 scripts/run/promote.sh --help 查看用法"
            TASK="$2"
            shift 2
            ;;
        --task=*)
            TASK="${1#*=}"
            shift
            ;;
        --date)
            [[ $# -ge 2 ]] || die "--date 需要 YYYYMMDD" "用 scripts/run/promote.sh --help 查看用法"
            DATE="$2"
            shift 2
            ;;
        --date=*)
            DATE="${1#*=}"
            shift
            ;;
        --name)
            [[ $# -ge 2 ]] || die "--name 需要 s<N>" "用 scripts/run/promote.sh --help 查看用法"
            NAME="$2"
            shift 2
            ;;
        --name=*)
            NAME="${1#*=}"
            shift
            ;;
        --dry-run)
            DRY=1
            shift
            ;;
        *)
            [[ -z "$ROOT" ]] || die "只能指定一个数据集根，多余参数：$1" "用 scripts/run/promote.sh --help 查看用法"
            ROOT="$1"
            shift
            ;;
    esac
done

[[ -n "$ROOT" ]] || die "缺少必填参数：<数据集根>" "示例：scripts/run/promote.sh captures/20261210_2030_pickcube_s1"
[[ "$ROOT" == /* ]] || ROOT="$REPO/${ROOT#./}"
[[ -d "$ROOT" ]] || die "数据集根不存在或不是目录：$ROOT" "确认 run/record.sh 已成功结束"
[[ -f "$ROOT/meta/info.json" ]] ||
    die "看起来不是 LeRobot 数据集根（缺少 meta/info.json）：$ROOT" "归档前先用 scripts/check/dataset.sh 确认路径"
# 已经在归档目录里的，直接拒绝（先于命名推断，避免报错指向不明）
ARCHIVE_ROOT="$(realpath -m "$PIPER_DATA_DIR")"
ROOT_REAL="$(realpath -m "$ROOT")"
case "$ROOT_REAL/" in
    "$ARCHIVE_ROOT"/*)
        die "该目录已经在 PIPER_DATA_DIR 下：$ROOT" "不要重复归档；需要换名字请手工处理"
        ;;
esac

if [[ -n "$EXPECT" && ! "$EXPECT" =~ ^[1-9][0-9]*$ ]]; then
    die "--expect-episodes 必须是正整数，当前为：$EXPECT" "示例：--expect-episodes 3"
fi

# ── 从目录名推断任务/日期/序号（captures/<YYYYMMDD_HHMM>_<task>_s<N>）───────
base="$(basename "$ROOT")"
if [[ -z "$TASK" || -z "$DATE" || -z "$NAME" ]]; then
    if [[ "$base" =~ ^([0-9]{8})_[0-9]{4}_(.+)_s([0-9]+)$ ]]; then
        DATE="${DATE:-${BASH_REMATCH[1]}}"
        TASK="${TASK:-${BASH_REMATCH[2]}}"
        NAME="${NAME:-s${BASH_REMATCH[3]}}"
    else
        die "无法从目录名推断任务/日期：$base" "用 --task/--date/--name 显式指定" "期望形如 20261210_2030_pickcube_s1"
    fi
fi

TARGET="$PIPER_DATA_DIR/$TASK/${DATE}_${NAME}"
TARGET_REAL="$(realpath -m "$TARGET")"

if [[ "$ROOT_REAL" == "$TARGET_REAL" ]]; then
    die "源路径与目标路径相同：$TARGET" "检查 --task/--date/--name 参数"
fi
if [[ -e "$TARGET" ]]; then
    die "归档目标已存在：$TARGET" "拒绝覆盖。换名字：--name s<N+1>" "或先人工确认该目录是否重复"
fi

# ── 校验（复用 check/dataset.sh）──────────────────────────────────────────────
say "归档前校验：$ROOT"
set +e
if [[ -n "$EXPECT" ]]; then
    "$REPO/scripts/check/dataset.sh" "$ROOT" --expect-episodes "$EXPECT"
else
    "$REPO/scripts/check/dataset.sh" "$ROOT"
fi
status=$?
set -e
if ((status != 0)); then
    printf '[错误] 校验未通过（退出码 %s），未移动任何文件。\n' "$status" >&2
    printf '       先按校验输出修复或重采；不要为了归档绕过校验。\n' >&2
    exit 2
fi

if ((DRY == 1)); then
    say "dry-run：将执行 mv $ROOT -> $TARGET"
    say "去掉 --dry-run 即归档。"
    exit 0
fi

# ── 移动 ───────────────────────────────────────────────────────────────────
mkdir -p "$(dirname "$TARGET")" || die "无法创建归档目录：$(dirname "$TARGET")" "检查 PIPER_DATA_DIR 的权限"
src_dev="$(stat -c %d "$ROOT")"
dst_dev="$(stat -c %d "$(dirname "$TARGET")")"
if [[ "$src_dev" != "$dst_dev" ]]; then
    say "注意：源与归档目录不在同一文件系统，mv 会复制后删除，大文件耗时更长。"
fi
mv -- "$ROOT" "$TARGET"
say "已归档：$TARGET"
say "复核：scripts/check/dataset.sh \"$TARGET\" --expect-episodes ${EXPECT:-<N>}"
