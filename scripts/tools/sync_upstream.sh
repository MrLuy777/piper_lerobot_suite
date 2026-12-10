#!/usr/bin/env bash
# scripts/tools/sync_upstream.sh —— 维护者用：对比本仓 vendored piper_collect 与上游。
#
# 默认只读：用 diff -ru 把差异打到 stdout，不修改任何文件。
# 加 --apply 才逐字复制上游源码/测试，并补回本仓 __init__.py 的三行版本常量。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# 维护者工具只对比源码，不应被本机 PIPER_* 配置干扰。
PIPER_SKIP_LOCAL_ENV=1
# shellcheck disable=SC1091
source "$REPO/scripts/env.sh"

# 本机默认值（仅用于省去每次传参），可传参覆盖：
#   scripts/tools/sync_upstream.sh /path/to/piper-collection
DEFAULT_UPSTREAM="/data/aaa_yz261209_tmp/piper_task_261209/data/piper-collection"

usage() {
    cat <<EOF
用法：scripts/tools/sync_upstream.sh [上游目录] [--apply] [-h|--help]

作用：
  默认（只读）：用 diff -ru 对比本仓 src/piper_collect 与 <上游>/piper_collect，
  把差异写到 stdout，不修改任何文件。适合同步前审计上游变化。
  --apply：逐字复制上游 7 个源文件与 2 个回归测试到本仓，并补回
  src/piper_collect/__init__.py 的三行版本常量（__upstream__ 等）。

参数：
  <上游目录>        piper-collection 仓库根；默认：
                    $DEFAULT_UPSTREAM
                    （本机默认值，可传参覆盖；也可传 <上游>/piper_collect 本身）
  --apply           采纳上游：复制文件。不加此参数时只 diff，不写文件
  -h, --help        显示本帮助并退出

输出与退出码：
  默认 diff 模式：差异走 stdout，状态提示走 stderr；
                    0 = 对比完成（有差异也是 0），1 = 路径/参数错误，2 = diff 自身失败
  --apply 模式：    0 = 复制完成，1 = 路径/文件缺失
  复制完成后会提示更新 VENDOR.md 的本地改动表，并跑回归测试。

示例：
  scripts/tools/sync_upstream.sh
  scripts/tools/sync_upstream.sh /path/to/piper-collection
  scripts/tools/sync_upstream.sh /path/to/piper-collection --apply

$(env_help)
EOF
}

UPSTREAM=""
APPLY=0

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --apply)
            APPLY=1
            shift
            ;;
        --)
            shift
            break
            ;;
        -*)
            die "未知参数：$1" "用 scripts/tools/sync_upstream.sh --help 查看用法"
            ;;
        *)
            [[ -z "$UPSTREAM" ]] || die "只能指定一个上游目录，多余参数：$1" "用 scripts/tools/sync_upstream.sh --help 查看用法"
            UPSTREAM="$1"
            shift
            ;;
    esac
done

if [[ -z "$UPSTREAM" && $# -gt 0 ]]; then
    UPSTREAM="$1"
    shift
fi
[[ $# -eq 0 ]] || die "多余参数：$*" "用 scripts/tools/sync_upstream.sh --help 查看用法"
[[ -n "$UPSTREAM" ]] || UPSTREAM="$DEFAULT_UPSTREAM"

# 允许用户直接指到 .../piper_collect，而不是仓库根。
if [[ -d "$UPSTREAM/piper_collect" ]]; then
    UPSTREAM_PKG="$UPSTREAM/piper_collect"
elif [[ -d "$UPSTREAM" && -f "$UPSTREAM/cli.py" ]]; then
    UPSTREAM_PKG="$UPSTREAM"
    UPSTREAM="$(cd "$UPSTREAM/.." && pwd)"
else
    die "上游目录不可用：$UPSTREAM" "确认它是 piper-collection 仓库根（含 piper_collect/）。" "本机默认：$DEFAULT_UPSTREAM；也可以显式传参。"
fi

LOCAL="$REPO/src/piper_collect"

if ((APPLY == 0)); then
    # ── 只读 diff 模式 ─────────────────────────────────────────────────────
    [[ -d "$LOCAL" ]] ||
        die "本仓缺少 $LOCAL，无法对比。" "先确认 vendored 源码存在；若需要采纳上游，用 --apply。"
    [[ -d "$UPSTREAM_PKG" ]] ||
        die "上游缺少 $UPSTREAM_PKG。" "确认上游目录，或运行：ls \"$UPSTREAM\""

    printf '对比：%s  <->  %s\n' "$LOCAL" "$UPSTREAM_PKG" >&2

    set +e
    diff -ru \
        --exclude='__pycache__' \
        --exclude='*.pyc' \
        "$LOCAL" "$UPSTREAM_PKG"
    status=$?
    set -e

    if ((status == 0)); then
        printf '没有差异。\n' >&2
        exit 0
    elif ((status == 1)); then
        printf '\n发现差异（diff 退出码 1）。以上只是审计输出，未修改任何文件。\n' >&2
        printf '采纳后请更新 VENDOR.md 的本地改动表，并跑回归测试。\n' >&2
        printf '确认要采纳时运行：scripts/tools/sync_upstream.sh %q --apply\n' "$UPSTREAM" >&2
        exit 0
    else
        printf '\n[错误] diff 执行失败，退出码 %s。检查上游路径权限后重试。\n' "$status" >&2
        exit 2
    fi
fi

# ── --apply 复制模式 ───────────────────────────────────────────────────────
[[ -d "$UPSTREAM_PKG" ]] ||
    die "上游缺少 $UPSTREAM_PKG。" "确认上游目录，或运行：ls \"$UPSTREAM\""

sources=(core.py camera.py dataset.py cli.py check.py __main__.py __init__.py)
for name in "${sources[@]}"; do
    [[ -f "$UPSTREAM_PKG/$name" ]] ||
        die "上游缺少文件：$UPSTREAM_PKG/$name" "确认上游版本；不要用 --apply 覆盖不完整的上游。"
done

mkdir -p "$LOCAL"

# 复制前抓住本仓已有的三行版本常量，复制后补回，避免 vendored 对账信息丢失。
existing_constants=""
if [[ -f "$LOCAL/__init__.py" ]]; then
    existing_constants="$(grep -E '^__(upstream|upstream_version|vendored_at)__ = ' "$LOCAL/__init__.py" || true)"
fi

for name in "${sources[@]}"; do
    cp "$UPSTREAM_PKG/$name" "$LOCAL/$name"
    printf '复制：%s\n' "$LOCAL/$name"
done

if ! grep -q '^__upstream__ = ' "$LOCAL/__init__.py"; then
    {
        printf '\n'
        if [[ -n "$existing_constants" ]]; then
            printf '%s\n' "$existing_constants"
        else
            printf '__upstream__ = "piper-single-can-collection"\n'
            printf '__upstream_version__ = "0.1.0"\n'
            printf '__vendored_at__ = "%s"\n' "$(date +%F)"
        fi
    } >>"$LOCAL/__init__.py"
    printf '补回版本常量：%s/__init__.py\n' "$LOCAL"
fi

# 回归测试也随上游同步（若上游带 tests/）。
upstream_tests=(test_piper_collect.py test_sampling_timing.py)
if [[ -d "$UPSTREAM/tests" ]]; then
    mkdir -p "$REPO/tests"
    for name in "${upstream_tests[@]}"; do
        if [[ -f "$UPSTREAM/tests/$name" ]]; then
            cp "$UPSTREAM/tests/$name" "$REPO/tests/$name"
            printf '复制：%s\n' "$REPO/tests/$name"
        else
            printf '提示：上游没有 tests/%s，跳过。\n' "$name" >&2
        fi
    done
fi

echo
say "同步完成。下一步："
printf '  1. git diff -- src/piper_collect tests\n'
printf '  2. 更新 VENDOR.md 的本地改动表（上游版本 / vendored 日期 / 改动范围）\n'
printf '  3. 跑回归测试（不需要硬件）\n'
