#!/usr/bin/env bash
# docs: docs/命令参考/check-dataset.md
# 数据集校验：先跑 schema/校验契约用例，再调用 piper-check 检查数据集。
# 设计：只读，不修改数据集；piper-check 的退出码原样透传。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/dataset.sh <数据集根> [--expect-episodes <N>]

选项：
  --expect-episodes <N>   要求实际 episode 数严格等于 N
  -h, --help              显示本帮助并退出

完整说明：docs/命令参考/check-dataset.md
EOF
}

ROOT=""
EXPECT_EPISODES=""

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --expect-episodes)
            [[ $# -ge 2 ]] || die "--expect-episodes 需要一个正整数"
            EXPECT_EPISODES="$2"
            shift 2
            ;;
        --expect-episodes=*)
            EXPECT_EPISODES="${1#*=}"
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
            [[ -z "$ROOT" ]] || die "只能指定一个数据集根，多余参数：$1"
            ROOT="$1"
            shift
            ;;
    esac
done

if [[ -z "$ROOT" && $# -gt 0 ]]; then
    ROOT="$1"
    shift
fi

[[ -n "$ROOT" ]] || die "缺少必填参数：<数据集根>"
[[ "$ROOT" == /* ]] || ROOT="$REPO/${ROOT#./}"
[[ $# -eq 0 ]] || die "多余参数：$*"
[[ -d "$ROOT" ]] || die "数据集根不存在或不是目录：$ROOT"
if [[ -n "$EXPECT_EPISODES" ]]; then
    [[ "$EXPECT_EPISODES" =~ ^[1-9][0-9]*$ ]] ||
        die "--expect-episodes 必须是正整数，当前为：$EXPECT_EPISODES"
fi

need_uv
need_venv
need_cmd piper-check

say "运行数据集契约用例：tests/test_01_schema.py tests/test_05_verify_contract.py"
run_pytest -q tests/test_01_schema.py tests/test_05_verify_contract.py ||
    die "数据集契约用例未通过"

CMD=(uv run --no-sync piper-check "$ROOT")
[[ -n "$EXPECT_EPISODES" ]] && CMD+=(--expect-episodes "$EXPECT_EPISODES")

say "将执行："
printf '  '
printf '%q ' "${CMD[@]}"
printf '\n\n'

set +e
"${CMD[@]}"
status=$?
set -e

echo
if ((status == 0)); then
    say "校验通过。"
elif ((status == 2)); then
    printf '[提示] 校验发现 issues（退出码 2），不要直接用于训练。\n' >&2
else
    printf '[错误] piper-check 执行失败，退出码 %s\n' "$status" >&2
fi

exit "$status"
