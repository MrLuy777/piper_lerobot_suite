#!/usr/bin/env bash
# docs: docs/命令参考/run-promote.md
# 数据集归档：先调用 check/dataset.sh 校验，再移动到 PIPER_DATA_DIR/<task>/<日期>_<名称>。
# 设计：校验只定义在 check/dataset.sh 一处；归档绝不覆盖已有目录。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/promote.sh <数据集根> [选项]

选项：
  --expect-episodes <N>   传给校验器，集数不符即拒绝归档
  --task <名称>           覆盖从目录名推断的任务名
  --date <YYYYMMDD>       覆盖从目录名推断的日期
  --name <名称>           覆盖归档名，默认从目录名推断（无序号时为 s1）
  --dry-run               只校验并打印目标路径，不移动
  -h, --help              显示本帮助并退出

完整说明：docs/命令参考/run-promote.md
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
            [[ $# -ge 2 ]] || die "--expect-episodes 需要一个正整数"
            EXPECT="$2"
            shift 2
            ;;
        --expect-episodes=*)
            EXPECT="${1#*=}"
            shift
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
        --date)
            [[ $# -ge 2 ]] || die "--date 需要 YYYYMMDD"
            DATE="$2"
            shift 2
            ;;
        --date=*)
            DATE="${1#*=}"
            shift
            ;;
        --name)
            [[ $# -ge 2 ]] || die "--name 需要 s<N>"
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
            [[ -z "$ROOT" ]] || die "只能指定一个数据集根，多余参数：$1"
            ROOT="$1"
            shift
            ;;
    esac
done

[[ -n "$ROOT" ]] || die "缺少必填参数：<数据集根>"
[[ "$ROOT" == /* ]] || ROOT="$REPO/${ROOT#./}"
[[ -d "$ROOT" ]] || die "数据集根不存在或不是目录：$ROOT"
[[ -f "$ROOT/meta/info.json" ]] || die "不是 LeRobot 数据集根（缺少 meta/info.json）：$ROOT"

# 已在归档目录里的直接拒绝，先于命名推断，避免报错指向不明。
ARCHIVE_ROOT="$(realpath -m "$PIPER_DATA_DIR")"
ROOT_REAL="$(realpath -m "$ROOT")"
case "$ROOT_REAL/" in
    "$ARCHIVE_ROOT"/*)
        die "该目录已经在 PIPER_DATA_DIR 下：$ROOT"
        ;;
esac

if [[ -n "$EXPECT" && ! "$EXPECT" =~ ^[1-9][0-9]*$ ]]; then
    die "--expect-episodes 必须是正整数，当前为：$EXPECT"
fi

# ── 从目录名推断任务/日期/序号 ─────────────────────────────────────────────
# 兼容两种暂存目录名：<YYYYMMDD>_<HHMM>_<task>（当前）与 <YYYYMMDD>_<HHMM>_<task>_s<N>（旧）。
# 新格式没有序号，归档名默认 s1；同日同名归档时用 --name 指定。
base="$(basename "$ROOT")"
if [[ "$base" =~ ^([0-9]{8})_[0-9]{4}_(.+)_s([0-9]+)$ ]]; then
    INFER_DATE="${BASH_REMATCH[1]}"
    INFER_TASK="${BASH_REMATCH[2]}"
    INFER_NAME="s${BASH_REMATCH[3]}"
elif [[ "$base" =~ ^([0-9]{8})_[0-9]{4}_(.+)$ ]]; then
    INFER_DATE="${BASH_REMATCH[1]}"
    INFER_TASK="${BASH_REMATCH[2]}"
    INFER_NAME="s1"
else
    INFER_DATE=""
    INFER_TASK=""
    INFER_NAME=""
fi

if [[ -z "$TASK" || -z "$DATE" || -z "$NAME" ]]; then
    [[ -n "$INFER_TASK" ]] ||
        die "无法从目录名推断任务/日期：$base（用 --task/--date/--name 显式指定）"
    DATE="${DATE:-$INFER_DATE}"
    TASK="${TASK:-$INFER_TASK}"
    NAME="${NAME:-$INFER_NAME}"
fi

TARGET="$PIPER_DATA_DIR/$TASK/${DATE}_${NAME}"
TARGET_REAL="$(realpath -m "$TARGET")"

if [[ "$ROOT_REAL" == "$TARGET_REAL" ]]; then
    die "源路径与目标路径相同：$TARGET"
fi
if [[ -e "$TARGET" ]]; then
    die "归档目标已存在：$TARGET"
fi

# ── 校验 ───────────────────────────────────────────────────────────────────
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
    exit 2
fi

if ((DRY == 1)); then
    say "dry-run：将执行 mv $ROOT -> $TARGET"
    exit 0
fi

# ── 移动 ───────────────────────────────────────────────────────────────────
mkdir -p "$(dirname "$TARGET")" || die "无法创建归档目录：$(dirname "$TARGET")"
src_dev="$(stat -c %d "$ROOT")"
dst_dev="$(stat -c %d "$(dirname "$TARGET")")"
if [[ "$src_dev" != "$dst_dev" ]]; then
    say "注意：源与归档目录不在同一文件系统，mv 会复制后删除。"
fi
mv -- "$ROOT" "$TARGET"
say "已归档：$TARGET"
