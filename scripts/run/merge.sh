#!/usr/bin/env bash
# docs: docs/命令参考/run-merge.md
# 数据集合并：先由 merge_dataset.py 校验各源 schema/标注并合并，再用 check/dataset.sh 复验。
# 设计：源只读；输出先写 partial 再原子改名；目标绝不覆盖，重名自动追加序号。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/merge.sh --out <输出父目录> [选项] <源根> <源根> [...]

选项：
  --out <目录>      合并结果的父目录，必须已存在；结果落在 <目录>/<名称>
  --name <名称>     输出目录名，默认 <YYYYMMDD_HHMM>_merged；重名自动追加 _2、_3
  --plan            只校验并打印计划，不创建目录、不合并
  -h, --help        显示本帮助并退出

源根至少两个，按命令行顺序拼接。完整说明：docs/命令参考/run-merge.md
EOF
}

OUT=""
NAME=""
PLAN=0
ROOTS=()

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --out)
            [[ $# -ge 2 ]] || die "--out 需要一个目录"
            OUT="$2"
            shift 2
            ;;
        --out=*)
            OUT="${1#*=}"
            shift
            ;;
        --name)
            [[ $# -ge 2 ]] || die "--name 需要一个名称"
            NAME="$2"
            shift 2
            ;;
        --name=*)
            NAME="${1#*=}"
            shift
            ;;
        --plan)
            PLAN=1
            shift
            ;;
        --)
            shift
            ROOTS+=("$@")
            break
            ;;
        -*)
            die "未知参数：$1"
            ;;
        *)
            ROOTS+=("$1")
            shift
            ;;
    esac
done

# ── 参数校验 ───────────────────────────────────────────────────────────────

[[ -n "$OUT" ]] || die "缺少必填参数：--out <输出父目录>"
[[ ${#ROOTS[@]} -ge 2 ]] || die "至少需要两个源根，当前只有 ${#ROOTS[@]} 个"
[[ "$OUT" == /* ]] || OUT="$REPO/${OUT#./}"
[[ -d "$OUT" ]] || die "输出父目录不存在：$OUT（先 mkdir，脚本不替你建）"

if [[ -n "$NAME" ]]; then
    [[ "$NAME" =~ ^[A-Za-z0-9_.-]+$ ]] ||
        die "--name 只能包含字母、数字、下划线、点和连字符：$NAME"
    [[ "$NAME" != "." && "$NAME" != ".." ]] || die "--name 不能是 . 或 .."
else
    NAME="$(date +%Y%m%d_%H%M)_merged"
fi

for index in "${!ROOTS[@]}"; do
    root="${ROOTS[$index]}"
    [[ "$root" == /* ]] || root="$REPO/${root#./}"
    [[ -d "$root" ]] || die "源根不存在或不是目录：$root"
    [[ -f "$root/meta/info.json" ]] ||
        die "不是 LeRobot 数据集根（缺少 meta/info.json）：$root"
    ROOTS[$index]="$root"
done

# 重名不覆盖：追加 _2、_3，与 run/train_act.sh 的产物目录规则一致。
BASE_NAME="$NAME"
suffix=1
while [[ -e "$OUT/$NAME" || -L "$OUT/$NAME" ]]; do
    suffix=$((suffix + 1))
    NAME="${BASE_NAME}_${suffix}"
done
TARGET="$OUT/$NAME"

need_uv
need_venv

CMD=(uv run --no-sync python "$REPO/scripts/lib/merge_dataset.py" --out "$TARGET" "${ROOTS[@]}")
((PLAN)) && CMD+=(--plan)

say "将执行："
printf '  '
printf '%q ' "${CMD[@]}"
printf '\n\n'

if ((PLAN)); then
    set +e
    "${CMD[@]}"
    status=$?
    set -e
    exit "$status"
fi

# 同一目标只允许一个合并进程；partial 目录由 Python 自己清理。
LOCK="$TARGET.lock"
mkdir "$LOCK" 2>/dev/null || die "同名合并正在进行（锁：$LOCK）；确认没有进程后再删锁"
cleanup() {
    [[ -d "$LOCK" ]] && rmdir "$LOCK" 2>/dev/null || true
}
trap cleanup EXIT

set +e
"${CMD[@]}"
status=$?
set -e
if ((status != 0)); then
    printf '[错误] 合并失败，退出码 %s；目标目录未生成。\n' "$status" >&2
    exit "$status"
fi

# ── 复验：合并器内部已跑过 piper-check，这里再走完整契约用例 ──────────────
META_OUT="$(uv run --no-sync python "$REPO/scripts/lib/dataset_meta.py" "$TARGET")" ||
    die "无法读取合并后数据集的 meta：$TARGET"
EPISODES=""
while IFS='=' read -r key value; do
    [[ -n "$key" ]] || continue
    case "$key" in
        META_EPISODES) EPISODES="$value" ;;
        META_TASK | META_LAYOUT_ID | META_FRAMES | META_SCHEMA) ;;
        *) die "数据集 meta 返回未知键：$key" ;;
    esac
done <<<"$META_OUT"
[[ "$EPISODES" =~ ^[1-9][0-9]*$ ]] || die "合并后集数无效：$EPISODES"

say "复验：scripts/check/dataset.sh $TARGET --expect-episodes $EPISODES"
set +e
scripts/check/dataset.sh "$TARGET" --expect-episodes "$EPISODES"
check_status=$?
set -e
if ((check_status != 0)); then
    printf '[错误] 合并结果未通过复验（退出码 %s）；数据集保留在 %s，先查再训练。\n' \
        "$check_status" "$TARGET" >&2
    exit "$check_status"
fi

say "合并完成：$TARGET"
say "下一步：从 configs/train/act_example.yaml 复制配置，把 dataset_root 指到上面的路径，"
say "        holdout_episodes 从 0..$((EPISODES - 1)) 里重选，task_name 建议带上批次标识。"
