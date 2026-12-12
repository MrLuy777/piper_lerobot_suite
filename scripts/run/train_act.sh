#!/usr/bin/env bash
# docs: docs/命令参考/run-train-act.md
# 正式训练入口：读 --config 指定的训练配置，切分数据集、生成净化配置、调用 lerobot-train、落 manifest。
# 设计：一次训练只认一份配置（--config），本脚本不提供单项覆盖，避免训练参数散落到命令行历史里。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/run/train_act.sh --config <训练配置> [选项]

选项：
  --config <yaml>  必填；训练配置路径，相对路径按仓库根解析
  --plan           只打印解析结果，不切分、不训练、不创建目录
  -h, --help       显示本帮助并退出

说明：数据集、任务名、输出父目录、步数、批大小、验证集索引全部在
      --config 指定的 yaml 里改，命令行不接受单项覆盖。
      没有现成配置时，从 configs/train/act_example.yaml 复制一份。

完整说明：docs/命令参考/run-train-act.md
EOF
}

CONFIG=""
PLAN=0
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
        --plan)
            PLAN=1
            shift
            ;;
        *)
            die "未知参数：$1（训练配置用 --config <yaml> 指定）"
            ;;
    esac
done

[[ -n "$CONFIG" ]] ||
    die "缺少必填参数：--config <训练配置>（模板：configs/train/act_example.yaml）"
[[ "$CONFIG" == /* ]] || CONFIG="$REPO/${CONFIG#./}"
[[ -f "$CONFIG" ]] || die "训练配置不存在：$CONFIG"
if [[ "$(realpath -m "$CONFIG")" == "$(realpath -m "$REPO/configs/train/act_example.yaml")" ]]; then
    die "act_example.yaml 是模板，先复制成自己的配置（如 configs/train/act.local.yaml）再训练"
fi

need_uv
need_venv

RUN_DATASET_ROOT=""
RUN_TASK_NAME=""
RUN_OUTPUT_PARENT=""
RUN_STEPS=""
RUN_BATCH_SIZE=""
RUN_VAL_EPISODES=""
RUN_EPISODES=""
RUN_FRAMES=""
RUN_SCHEMA=""
RUN_TRAIN_EPISODES=""

# ── 读取 _run 段（白名单赋值，不 eval）────────────────────────────────────
_load_train_vars() {
    local out="" key="" value=""
    out="$(uv run --no-sync python "$REPO/scripts/lib/train_config.py" run "$CONFIG")" ||
        die "读取训练配置失败（config_reader train_config run）"
    while IFS='=' read -r key value; do
        [[ -n "$key" ]] || continue
        case "$key" in
            RUN_DATASET_ROOT | RUN_TASK_NAME | RUN_OUTPUT_PARENT | RUN_STEPS | \
                RUN_BATCH_SIZE | RUN_VAL_EPISODES | RUN_EPISODES | RUN_FRAMES | \
                RUN_SCHEMA | RUN_TRAIN_EPISODES)
                printf -v "$key" '%s' "$value"
                ;;
            *)
                die "训练配置返回未知键：$key"
                ;;
        esac
    done <<<"$out"
}

_load_train_vars

[[ -n "$RUN_DATASET_ROOT" ]] || die "训练配置 $CONFIG 的 dataset_root 为空"
[[ -d "$RUN_DATASET_ROOT/meta" ]] ||
    die "不是 LeRobot 数据集根：$RUN_DATASET_ROOT"

# ── 输出目录：<父目录>/<YYYYMMDD_HHMM>_<task_name>，复用则追加序号 ────────
STAMP=$(date +%Y%m%d_%H%M)
OUT_DIR="$RUN_OUTPUT_PARENT/${STAMP}_${RUN_TASK_NAME}"
SEQUENCE=1
while [[ -e "$OUT_DIR" ]]; do
    SEQUENCE=$((SEQUENCE + 1))
    OUT_DIR="$RUN_OUTPUT_PARENT/${STAMP}_${RUN_TASK_NAME}_${SEQUENCE}"
done

SPLIT_DIR="$OUT_DIR/split"
TRAIN_ROOT="$RUN_DATASET_ROOT"
VAL_ROOT=""
[[ -n "$RUN_VAL_EPISODES" ]] && {
    TRAIN_ROOT="$SPLIT_DIR/train"
    VAL_ROOT="$SPLIT_DIR/val"
}
# lerobot 的 validate() 要求 output_dir 不存在，所以本脚本的产物留在 OUT_DIR，
# 交给 lerobot 的目录是它的子目录 train_out/。
TRAIN_OUT="$OUT_DIR/train_out"
RESOLVED="$OUT_DIR/resolved_config.yaml"

echo
say "训练配置：$CONFIG"
say "任务：$RUN_TASK_NAME"
say "数据集：$RUN_DATASET_ROOT（$RUN_EPISODES 集 / $RUN_FRAMES 帧 / $RUN_SCHEMA）"
if [[ -n "$RUN_VAL_EPISODES" ]]; then
    say "切分：train $RUN_TRAIN_EPISODES 集 / val 索引 $RUN_VAL_EPISODES"
else
    say "切分：不切，全部 $RUN_EPISODES 集用于训练"
fi
say "步数：$RUN_STEPS；batch：$RUN_BATCH_SIZE"
say "输出目录：$OUT_DIR"

if ((PLAN == 1)); then
    say "计划模式：不切分、不训练、不创建目录。"
    exit 0
fi

mkdir -p "$OUT_DIR" || die "无法创建输出目录：$OUT_DIR"

# ── 1) 切分（可选）────────────────────────────────────────────────────────
if [[ -n "$RUN_VAL_EPISODES" ]]; then
    say "切分数据集…"
    uv run --no-sync python "$REPO/scripts/lib/split_dataset.py" \
        "$RUN_DATASET_ROOT" "$RUN_VAL_EPISODES" "$SPLIT_DIR" >/dev/null ||
        die "数据集切分失败"
fi

# ── 2) 生成交给 lerobot 的净化配置 ─────────────────────────────────────────
# render 用源根校验 val 索引、用切分后的训练根训练
uv run --no-sync python "$REPO/scripts/lib/train_config.py" render \
    "$CONFIG" "$RESOLVED" "$RUN_DATASET_ROOT" "$TRAIN_ROOT" "$TRAIN_OUT" ||
    die "生成训练配置失败"
say "生成配置：$RESOLVED"

# ── 3) 闸门：数据集校验 ────────────────────────────────────────────────────
CHECK_LOG="$OUT_DIR/dataset_check.log"
say "数据集校验（日志：$CHECK_LOG）…"
set +e
"$REPO/scripts/check/dataset.sh" "$TRAIN_ROOT" >"$CHECK_LOG" 2>&1
CHECK_STATUS=$?
set -e
if ((CHECK_STATUS != 0)); then
    tail -20 "$CHECK_LOG" >&2 || true
    die "数据集校验未通过（见 $CHECK_LOG），未开始训练"
fi

# ── 4) 训练 ───────────────────────────────────────────────────────────────
TRAIN_LOG="$OUT_DIR/train.log"
STARTED_AT=$(date -Iseconds)
echo
say "开始训练（ACCELERATE_MIXED_PRECISION=bf16；日志：$TRAIN_LOG）…"
set +e
# 用 tee 把 stdout/stderr 落到 train.log；退出码必须取 PIPESTATUS[0]，
# 否则会被 tee 的 0 覆盖，训练失败也会被记成成功。
ACCELERATE_MIXED_PRECISION=bf16 uv run --no-sync lerobot-train --config_path="$RESOLVED" 2>&1 |
    tee "$TRAIN_LOG"
STATUS=${PIPESTATUS[0]}
set -e
FINISHED_AT=$(date -Iseconds)

# ── 5) manifest：这次训练的身份证 ─────────────────────────────────────────
export MANIFEST_REPO="$REPO"
export MANIFEST_PATH="$OUT_DIR/train_manifest.json"
export M_TASK="$RUN_TASK_NAME"
export M_DATASET="$RUN_DATASET_ROOT"
export M_TRAIN_ROOT="$TRAIN_ROOT"
export M_VAL_ROOT="$VAL_ROOT"
export M_OUT_DIR="$OUT_DIR"
export M_TRAIN_OUT="$TRAIN_OUT"
export M_TRAIN_LOG="$TRAIN_LOG"
export M_RESOLVED="$RESOLVED"
export M_CONFIG="$CONFIG"
export M_STEPS="$RUN_STEPS"
export M_BATCH_SIZE="$RUN_BATCH_SIZE"
export M_VAL_EPISODES="$RUN_VAL_EPISODES"
export M_EPISODES="$RUN_EPISODES"
export M_FRAMES="$RUN_FRAMES"
export M_SCHEMA="$RUN_SCHEMA"
export M_TRAIN_EPISODES="$RUN_TRAIN_EPISODES"
export M_STARTED_AT="$STARTED_AT"
export M_FINISHED_AT="$FINISHED_AT"
export M_STATUS="$STATUS"

uv run --no-sync python - <<'PY' || printf '[提示] manifest 写入失败，不影响已产出的权重\n' >&2
import json
import os
import subprocess
from pathlib import Path


def run(cmd: list[str], cwd: str | None = None) -> str:
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
        return done.stdout.strip()
    except OSError:
        return ""


def torch_info() -> dict:
    try:
        import torch

        info = {
            "version": torch.__version__,
            "cuda_build": torch.version.cuda,
            "cuda_available": bool(torch.cuda.is_available()),
        }
        if torch.cuda.is_available():
            info["gpu"] = torch.cuda.get_device_name(0)
        return info
    except Exception as exc:  # noqa: BLE001 - 记录事实即可，不影响训练结论
        return {"error": str(exc)}


repo = os.environ["MANIFEST_REPO"]
val = os.environ.get("M_VAL_EPISODES", "")
manifest = {
    "task_name": os.environ["M_TASK"],
    "config": os.environ["M_CONFIG"],
    "resolved_config": os.environ["M_RESOLVED"],
    "dataset_root": os.environ["M_DATASET"],
    "train_root": os.environ["M_TRAIN_ROOT"],
    "val_root": os.environ.get("M_VAL_ROOT") or None,
    "dataset": {
        "episodes": int(os.environ["M_EPISODES"]),
        "frames": int(os.environ["M_FRAMES"]),
        "codebase_version": os.environ["M_SCHEMA"],
        "train_episodes": int(os.environ["M_TRAIN_EPISODES"]),
        "val_episodes": [int(item) for item in val.split(",") if item.strip()],
    },
    "train": {
        "steps": int(os.environ["M_STEPS"]),
        "batch_size": int(os.environ["M_BATCH_SIZE"]),
    },
    "output_dir": os.environ["M_OUT_DIR"],
    "train_output": os.environ["M_TRAIN_OUT"],
    "train_log": os.environ["M_TRAIN_LOG"],
    "git": {
        "commit": run(["git", "rev-parse", "--short", "HEAD"], cwd=repo),
        "dirty": bool(run(["git", "status", "--porcelain"], cwd=repo)),
    },
    "torch": torch_info(),
    "started_at": os.environ["M_STARTED_AT"],
    "finished_at": os.environ["M_FINISHED_AT"],
    "exit_code": int(os.environ["M_STATUS"]),
}

Path(os.environ["MANIFEST_PATH"]).write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
print(f"MANIFEST={os.environ['MANIFEST_PATH']}")
PY

echo
if ((STATUS == 0)); then
    say "训练完成：$TRAIN_OUT"
    say "复现依据：resolved_config.yaml + train_manifest.json（都在 $OUT_DIR）"
    say "下一步：离线审计（首步误差 vs hold 基线），过线才谈实机。"
else
    printf '[错误] 训练失败，退出码 %s；产物与 manifest 仍在 %s\n' "$STATUS" "$OUT_DIR" >&2
fi

exit "$STATUS"
