#!/usr/bin/env bash
# docs: docs/命令参考/run-eval-offline.md
# 离线评估入口：读 --config 指定的评估配置，在留出集上评估 checkpoint，写 offline_metrics.json。
# 设计：评估不改训练循环，可对任意 checkpoint / 任意 episode 子集独立重跑。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/eval_offline.sh --config <评估配置> [选项]

选项：
  --config <yaml>   必填；评估配置路径，相对路径按仓库根解析
  --run <目录>       覆盖配置里的 run（train+eval 时由训练脚本注入）
  --allow-train     允许评估集与训练集重叠（评训练集做拟合上限时用）
  --device <设备>    cpu|cuda，默认按 checkpoint 里的 device
  --batch-size <N>   一个前向的样本数，默认 16
  --passes <N>       loss 前向次数取均值，默认 3（VAE 采样有噪声）
  --plan             只打印解析结果，不加载模型
  -h, --help         显示本帮助并退出

说明：评估集、checkpoint、数据集根全部在 --config 指定的 yaml 里改；
      命令行不接受 episodes 覆盖，避免评估口径散落到历史里。
      没有现成配置时，从 configs/eval/act_example.yaml 复制一份。

完整说明：docs/命令参考/run-eval-offline.md
EOF
}

CONFIG=""
ARGS=()

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --config)
            [[ $# -ge 2 ]] || die "--config 需要一个 yaml 路径"
            CONFIG="$2"
            shift 2
            ;;
        --config=*)
            CONFIG="${1#*=}"
            shift
            ;;
        --run | --device | --batch-size | --passes)
            [[ $# -ge 2 ]] || die "$1 需要一个值"
            ARGS+=("$1" "$2")
            shift 2
            ;;
        --run=* | --device=* | --batch-size=* | --passes=*)
            ARGS+=("$1")
            shift
            ;;
        --allow-train | --plan)
            ARGS+=("$1")
            shift
            ;;
        *)
            die "未知参数：$1（评估配置用 --config <yaml> 指定）"
            ;;
    esac
done

[[ -n "$CONFIG" ]] ||
    die "缺少必填参数：--config <评估配置>（模板：configs/eval/act_example.yaml）"
[[ "$CONFIG" == /* ]] || CONFIG="$REPO/${CONFIG#./}"
[[ -f "$CONFIG" ]] || die "评估配置不存在：$CONFIG"
if [[ "$(realpath -m "$CONFIG")" == "$(realpath -m "$REPO/configs/eval/act_example.yaml")" ]]; then
    die "act_example.yaml 是模板，先复制成自己的配置（如 configs/eval/act.local.yaml）再评估"
fi

need_uv
need_venv

uv run --no-sync python "$REPO/scripts/lib/eval_offline.py" --config "$CONFIG" "${ARGS[@]+"${ARGS[@]}"}"
