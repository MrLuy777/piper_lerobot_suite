#!/usr/bin/env bash
# docs: docs/命令参考/run-promote.md
# 数据集归档：先调用 check/dataset.sh 校验，再移动到 PIPER_DATA_DIR/<task>/<暂存目录名>。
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
  --task <名称>           覆盖从数据集 meta 读到的任务名
  --name <名称>           覆盖归档名，默认沿用暂存目录名
  --dry-run               只校验并打印目标路径，不移动
  -h, --help              显示本帮助并退出

完整说明：docs/命令参考/run-promote.md
EOF
}

ROOT=""
EXPECT=""
TASK=""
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
        --name)
            [[ $# -ge 2 ]] || die "--name 需要一个归档名"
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

# ── 任务名取数据集自述，归档名沿用整个暂存目录名 ───────────────────────────
# 暂存目录名是 <YYYYMMDD>_<HHMM>_<task>_<layout_id>，布局后缀让目录名无法再切出任务名，
# 所以任务名改读 meta/piper_collection.json（采集时自己写的）。
base="$(basename "$ROOT")"

if [[ -z "$TASK" ]]; then
    need_uv
    need_venv
    META_OUT="$(uv run --no-sync python "$REPO/scripts/lib/dataset_meta.py" "$ROOT")" ||
        die "无法读取数据集 meta：$ROOT（用 --task 显式指定）"
    while IFS='=' read -r key value; do
        [[ -n "$key" ]] || continue
        case "$key" in
            META_TASK) TASK="$value" ;;
            META_LAYOUT_ID | META_EPISODES | META_FRAMES | META_SCHEMA) ;;
            *) die "数据集 meta 返回未知键：$key" ;;
        esac
    done <<<"$META_OUT"
fi

[[ -n "$TASK" ]] || die "无法确定任务名：$ROOT 的 meta 缺 task，用 --task 指定"
[[ "$TASK" =~ ^[A-Za-z0-9_.-]+$ ]] ||
    die "任务名只能包含字母、数字、下划线、点和连字符：$TASK"
NAME="${NAME:-$base}"

TARGET="$PIPER_DATA_DIR/$TASK/$NAME"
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
