#!/usr/bin/env bash
# scripts/check/dataset.sh —— 用 piper-check 校验录好的数据集，退出码原样透传。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/dataset.sh <数据集根> [--expect-episodes <N>] [-h|--help]

作用：
  调用 piper-check 检查数据集：episode/frame 数、必需字段、NaN、CAN 频率、
  消息/相机年龄、goal 标注数量等。只读，不修改数据集。

参数：
  <数据集根>             必填；scripts/run/record.sh 结束时打印的 root；相对路径按仓库根解析
  --expect-episodes <N>  可选；要求实际 episode 数严格等于 N
  -h, --help             显示本帮助并退出

$(env_help)

退出码（与 piper-check 一致）：
  0  校验通过，无 issues
  2  校验完成但发现问题（JSON 里的 issues 非空）
  1  参数/路径/依赖问题（脚本在调用 piper-check 前就拒绝）

示例：
  scripts/check/dataset.sh captures/20261210_1530_pickcube_s1
  scripts/check/dataset.sh captures/20261210_1530_pickcube_s1 --expect-episodes 3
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
            [[ $# -ge 2 ]] || die "--expect-episodes 需要一个正整数" "示例：--expect-episodes 3"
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
            die "未知参数：$1" "用 scripts/check/dataset.sh --help 查看用法"
            ;;
        *)
            [[ -z "$ROOT" ]] || die "只能指定一个数据集根，多余参数：$1" "用 scripts/check/dataset.sh --help 查看用法"
            ROOT="$1"
            shift
            ;;
    esac
done

# 允许把数据集根放在选项后面：scripts/check/dataset.sh --expect-episodes 3 <root>
if [[ -z "$ROOT" && $# -gt 0 ]]; then
    ROOT="$1"
    shift
fi

[[ -n "$ROOT" ]] || die "缺少必填参数：<数据集根>" "示例：scripts/check/dataset.sh captures/20261210_1530_pickcube_s1" "不知道路径时，看 scripts/run/record.sh 结束时的“下一步校验”提示。"
# 相对路径按仓库根解析（脚本可在任意目录执行，不依赖当前 cwd）。
[[ "$ROOT" == /* ]] || ROOT="$REPO/${ROOT#./}"
[[ $# -eq 0 ]] || die "多余参数：$*" "用 scripts/check/dataset.sh --help 查看用法"
[[ -d "$ROOT" ]] || die "数据集根不存在或不是目录：$ROOT" "确认 scripts/run/record.sh 已成功结束，或检查路径是否写错。" "查看已有采集：ls -1 \"$PIPER_CAPTURES_DIR\""
if [[ -n "$EXPECT_EPISODES" ]]; then
    [[ "$EXPECT_EPISODES" =~ ^[1-9][0-9]*$ ]] ||
        die "--expect-episodes 必须是正整数，当前为：$EXPECT_EPISODES" "示例：--expect-episodes 3"
fi

need_uv
need_venv
need_cmd piper-check

say "运行数据集契约用例：tests/test_01_schema.py tests/test_05_verify_contract.py"
run_pytest -q tests/test_01_schema.py tests/test_05_verify_contract.py \
    || die "数据集契约用例未通过" "schema 或校验契约被改坏；先修代码，再验真机数据。"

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
    say "校验通过。归档：scripts/run/promote.sh \"$ROOT\"${EXPECT_EPISODES:+ --expect-episodes $EXPECT_EPISODES}"
    say "归档后可继续：scripts/run/train_smoke.sh <root>（仅验证训练管线能跑通）。"
elif ((status == 2)); then
    printf '[提示] 校验发现 issues（退出码 2）。先按上面的 JSON issues 修复或重采，不要直接用于训练。\n' >&2
    printf '       重采示例：scripts/run/record.sh --task "%s" --episodes %s\n' "$PIPER_TASK" "${EXPECT_EPISODES:-3}" >&2
else
    printf '[错误] piper-check 执行失败，退出码 %s。\n' "$status" >&2
    printf '       若是导入/命令缺失：在仓库根运行 uv sync 后重试。\n' >&2
fi

exit "$status"
