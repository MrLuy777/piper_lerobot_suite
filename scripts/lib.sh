#!/usr/bin/env bash
# docs: docs/命令参考/lib.md
# 公共库：仓库根、PIPER_* 默认值与 configs 加载、错误输出、依赖检查、配置读取。
# 设计：被 scripts/*.sh source；函数只做取值与校验，不落盘、不碰硬件。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

# ── 输出与失败 ─────────────────────────────────────────────────────────────

say() {
    printf '[piper] %s\n' "$*"
}

die() {
    printf '[错误] %s\n' "$1" >&2
    exit 1
}

# ── 依赖检查 ───────────────────────────────────────────────────────────────

need_uv() {
    command -v uv >/dev/null 2>&1 || die "未找到 uv 命令"
}

need_venv() {
    [[ -d "$REPO/.venv" ]] || die "未找到 $REPO/.venv"
    [[ -x "$REPO/.venv/bin/python" ]] || die "$REPO/.venv 不完整（缺少 bin/python）"
}

need_cmd() {
    local name="${1:?need_cmd 需要命令名}"
    [[ -x "$REPO/.venv/bin/$name" ]] || die "未找到命令 $name（$REPO/.venv/bin/$name）"
}

# ── PIPER_* 配置 ───────────────────────────────────────────────────────────

_piper_defaults() {
    PIPER_CAN="${PIPER_CAN:-can0}"
    PIPER_DATA_DIR="${PIPER_DATA_DIR:-$REPO/../50_datasets}"
    PIPER_FPS="${PIPER_FPS:-10}"
    PIPER_TASK="${PIPER_TASK:-pickcube}"
    PIPER_EPISODE_SECONDS="${PIPER_EPISODE_SECONDS:-20}"
    PIPER_CAPTURES_DIR="${PIPER_CAPTURES_DIR:-$REPO/captures}"
}

# local.env 可以只写部分键，也可以把值留空；两种情况都回退到内置默认值。
_piper_defaults
if [[ "${PIPER_SKIP_LOCAL_ENV:-0}" != "1" && -f "$REPO/configs/local.env" ]]; then
    # shellcheck disable=SC1091
    source "$REPO/configs/local.env" || die "configs/local.env 无法被 shell 解析"
    _piper_defaults
fi

# 相对路径一律按仓库根解析，不依赖当前工作目录。
_env_abspath() {
    local value="$1"
    if [[ "$value" == /* ]]; then
        printf '%s\n' "$value"
    else
        printf '%s\n' "$REPO/${value#./}"
    fi
}

PIPER_DATA_DIR=$(_env_abspath "$PIPER_DATA_DIR")
PIPER_CAPTURES_DIR=$(_env_abspath "$PIPER_CAPTURES_DIR")

# ── configs 读取 ───────────────────────────────────────────────────────────

# config_reader.py 输出 KEY=VALUE；这里按白名单赋值，不 eval。
_load_config() {
    local module="$1"
    shift
    local out
    out="$(uv run --no-sync python "$REPO/scripts/lib/config_reader.py" "$module" "$@")" ||
        die "读取配置失败（config_reader $module）"
    while IFS='=' read -r key value; do
        [[ -n "$key" ]] || continue
        case "$key" in
            CAM_EXT | CAM_WRI | CAM_WIDTH | CAM_HEIGHT | CAM_FPS | \
                TASK_NAME | TASK_DESCRIPTION | TASK_EPISODE_SECONDS | \
                TASK_REGIONS_CSV | TASK_NOTES)
                printf -v "$key" '%s' "$value"
                ;;
            *)
                die "配置读取返回未知键：$key"
                ;;
        esac
    done <<<"$out"
}

# read_cameras [--allow-missing]：导出 CAM_EXT / CAM_WRI / CAM_WIDTH / CAM_HEIGHT / CAM_FPS。
read_cameras() {
    local cfg="$REPO/configs/cameras.toml"
    [[ -f "$cfg" ]] || die "缺少相机配置：$cfg"
    need_venv

    if [[ "${1:-}" == "--allow-missing" ]]; then
        _load_config cameras "$cfg" --allow-missing
    else
        _load_config cameras "$cfg"
    fi
    export CAM_EXT CAM_WRI CAM_WIDTH CAM_HEIGHT CAM_FPS
    say "相机配置：external=$CAM_EXT | wrist=$CAM_WRI | ${CAM_WIDTH}x${CAM_HEIGHT}@${CAM_FPS}fps"
}

# read_task <名称>：导出 TASK_NAME / TASK_DESCRIPTION / TASK_EPISODE_SECONDS /
# TASK_REGIONS_CSV / TASK_NOTES。
read_task() {
    local name="${1:-}"
    [[ -n "$name" ]] || die "read_task 需要一个任务名"
    local cfg="$REPO/configs/tasks.yaml"
    [[ -f "$cfg" ]] || die "缺少任务定义：$cfg"
    need_venv

    _load_config task "$cfg" "$name"
    export TASK_NAME TASK_DESCRIPTION TASK_EPISODE_SECONDS TASK_REGIONS_CSV TASK_NOTES
}

# ── pytest ─────────────────────────────────────────────────────────────────

run_pytest() {
    env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
        uv run --no-sync pytest "$@"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    printf '[提示] scripts/lib.sh 由 scripts/*.sh source，不单独执行。\n' >&2
    printf '       说明见 docs/命令参考/lib.md\n' >&2
    exit 1
fi
