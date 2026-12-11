#!/usr/bin/env bash
# docs: docs/命令参考/tools-sync-upstream.md
# 维护者工具：对比或采纳上游 piper_collect（默认只 diff，--apply 才复制）。
# 设计：默认只读；复制时保留本仓 __init__.py 的版本常量，并同步上游回归测试。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PIPER_SKIP_LOCAL_ENV=1
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

DEFAULT_UPSTREAM="/data/aaa_yz261209_tmp/piper_task_261209/data/piper-collection"

usage() {
    cat <<EOF
用法：scripts/tools/sync_upstream.sh [上游目录] [--apply]

选项：
  --apply       采纳上游：复制源文件与回归测试（默认只 diff）
  -h, --help    显示本帮助并退出

上游目录缺省值：$DEFAULT_UPSTREAM
完整说明：docs/命令参考/tools-sync-upstream.md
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
            die "未知参数：$1"
            ;;
        *)
            [[ -z "$UPSTREAM" ]] || die "只能指定一个上游目录，多余参数：$1"
            UPSTREAM="$1"
            shift
            ;;
    esac
done

if [[ -z "$UPSTREAM" && $# -gt 0 ]]; then
    UPSTREAM="$1"
    shift
fi
[[ $# -eq 0 ]] || die "多余参数：$*"
[[ -n "$UPSTREAM" ]] || UPSTREAM="$DEFAULT_UPSTREAM"

# 允许直接指到 .../piper_collect。
if [[ -d "$UPSTREAM/piper_collect" ]]; then
    UPSTREAM_PKG="$UPSTREAM/piper_collect"
elif [[ -d "$UPSTREAM" && -f "$UPSTREAM/cli.py" ]]; then
    UPSTREAM_PKG="$UPSTREAM"
    UPSTREAM="$(cd "$UPSTREAM/.." && pwd)"
else
    die "上游目录不可用：$UPSTREAM"
fi

LOCAL="$REPO/src/piper_collect"

if ((APPLY == 0)); then
    [[ -d "$LOCAL" ]] || die "本仓缺少 $LOCAL"
    [[ -d "$UPSTREAM_PKG" ]] || die "上游缺少 $UPSTREAM_PKG"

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
        printf '\n发现差异（diff 退出码 1），未修改任何文件。\n' >&2
        exit 0
    else
        printf '\n[错误] diff 执行失败，退出码 %s\n' "$status" >&2
        exit 2
    fi
fi

# ── --apply ────────────────────────────────────────────────────────────────
[[ -d "$UPSTREAM_PKG" ]] || die "上游缺少 $UPSTREAM_PKG"

sources=(core.py camera.py dataset.py cli.py check.py __main__.py __init__.py)
for name in "${sources[@]}"; do
    [[ -f "$UPSTREAM_PKG/$name" ]] || die "上游缺少文件：$UPSTREAM_PKG/$name"
done

mkdir -p "$LOCAL"

# 复制前抓取版本常量，复制后补回。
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

say "同步完成。"
