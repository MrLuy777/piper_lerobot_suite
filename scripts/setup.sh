#!/usr/bin/env bash
# docs: docs/命令参考/setup.md
# 一键安装系统工具链（ip/candump/v4l2-ctl/ffmpeg）、Python 3.11 .venv 依赖并执行环境自检。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

BACKEND=""
PREVIEW=0
USE_APT=1
RUN_CHECK=1
DRY_RUN=0

usage() {
    cat <<EOF
用法：bash scripts/setup.sh [选项]

一键配置运行环境：
  1) 检查并用 apt 按需安装 iproute2 / can-utils / v4l-utils / ffmpeg
  2) 调用 uv sync 创建 Python 3.11 .venv 并安装项目依赖（自动识别 GPU / CPU）
  3) 若缺少 configs/machine.toml，从 configs/machine.example.toml 初始化模板
  4) 执行 piper-suite check env 自检

选项：
  --cuda          强制安装 PyTorch CUDA 依赖（默认检测到 nvidia-smi 时自动启用）
  --cpu           强制安装 PyTorch CPU 依赖
  --preview       额外安装 preview extra（opencv-python，用于 --preview 预览弹窗）
  --no-apt        跳过 apt 系统工具链安装（仅同步 Python 依赖并做非严格工具检查）
  --skip-check    安装完成后跳过 piper-suite check env
  --dry-run       仅打印将执行的步骤与命令，不改动系统或环境
  -h, --help      显示本帮助并退出

完整说明：docs/命令参考/setup.md
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --cuda)
            [[ "$BACKEND" == "cpu" ]] && die "--cuda 与 --cpu 不能同时指定"
            BACKEND="cuda"
            shift
            ;;
        --cpu)
            [[ "$BACKEND" == "cuda" ]] && die "--cuda 与 --cpu 不能同时指定"
            BACKEND="cpu"
            shift
            ;;
        --preview)
            PREVIEW=1
            shift
            ;;
        --no-apt)
            USE_APT=0
            shift
            ;;
        --skip-check)
            RUN_CHECK=0
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            die "未知参数：$1（查看帮助：bash scripts/setup.sh --help）"
            ;;
    esac
done

run_or_plan() {
    if ((DRY_RUN)); then
        printf '[dry-run]'
        printf ' %q' "$@"
        printf '\n'
    else
        "$@"
    fi
}

find_uv() {
    if command -v uv >/dev/null 2>&1; then
        command -v uv
        return 0
    fi
    local candidate
    for candidate in /snap/bin/uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [[ -x "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

# 1. 系统工具链
if ((USE_APT)); then
    missing_pkgs=()
    command -v ip >/dev/null 2>&1 || missing_pkgs+=(iproute2)
    command -v candump >/dev/null 2>&1 || missing_pkgs+=(can-utils)
    command -v v4l2-ctl >/dev/null 2>&1 || missing_pkgs+=(v4l-utils)
    command -v ffmpeg >/dev/null 2>&1 || missing_pkgs+=(ffmpeg)

    if ((${#missing_pkgs[@]} > 0)); then
        say "待安装系统包：${missing_pkgs[*]}"
        if ! command -v apt-get >/dev/null 2>&1; then
            if ((DRY_RUN)); then
                say "[dry-run] 未检测到 apt-get，需手工安装：${missing_pkgs[*]}"
            else
                die "未检测到 apt-get，请手动安装：${missing_pkgs[*]}"
            fi
        elif [[ "$(id -u)" -eq 0 ]]; then
            run_or_plan apt-get update
            run_or_plan apt-get install -y "${missing_pkgs[@]}"
        else
            run_or_plan sudo apt-get update
            run_or_plan sudo apt-get install -y "${missing_pkgs[@]}"
        fi
    else
        say "系统工具链（ip/candump/v4l2-ctl/ffmpeg）已齐备，跳过 apt"
    fi
else
    say "已跳过 apt 系统工具安装（--no-apt）"
fi

# 2. uv 与 Python 环境
UV_BIN="$(find_uv || true)"
if [[ -z "$UV_BIN" ]]; then
    if ((DRY_RUN)); then
        say "[dry-run] 未检测到 uv，将安装 uv（curl -LsSf https://astral.sh/uv/install.sh | sh）"
        UV_BIN="uv"
    else
        command -v curl >/dev/null 2>&1 || die "未找到 uv 且缺少 curl；请先安装 uv：https://docs.astral.sh/uv/"
        say "未检测到 uv，正在通过官方脚本安装..."
        curl -LsSf https://astral.sh/uv/install.sh | sh
        export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
        UV_BIN="$(find_uv || true)"
        [[ -n "$UV_BIN" ]] || die "uv 安装后仍未在 PATH 中找到，请重新打开终端或手动将其加入 PATH"
    fi
fi

if [[ -z "$BACKEND" ]]; then
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi >/dev/null 2>&1; then
        BACKEND="cuda"
    else
        BACKEND="cpu"
    fi
fi

sync_args=(sync --extra "$BACKEND")
if ((PREVIEW)); then
    sync_args+=(--extra preview)
fi

say "同步 Python 3.11 虚拟环境（backend=$BACKEND, preview=$PREVIEW）..."
if ((DRY_RUN)); then
    printf '[dry-run] (cd %q && env -u PYTHONPATH -u VIRTUAL_ENV %q' "$REPO" "$UV_BIN"
    printf ' %q' "${sync_args[@]}"
    printf ')\n'
else
    (
        cd "$REPO"
        env -u PYTHONPATH -u VIRTUAL_ENV "$UV_BIN" "${sync_args[@]}"
    )
fi

# 3. 本机硬件配置模板
MACHINE_CFG="$REPO/configs/machine.toml"
MACHINE_EXAMPLE="$REPO/configs/machine.example.toml"
if [[ ! -e "$MACHINE_CFG" ]]; then
    say "初始化本机配置模板：configs/machine.toml"
    run_or_plan cp "$MACHINE_EXAMPLE" "$MACHINE_CFG"
else
    say "已存在 configs/machine.toml，保留现有配置"
fi

# 4. 环境自检
if ((RUN_CHECK)); then
    check_args=(check env)
    if ((USE_APT)); then
        check_args+=(--strict-tools)
    fi
    say "执行环境自检：piper-suite ${check_args[*]}"
    if ((DRY_RUN)); then
        printf '[dry-run] env -u PYTHONPATH -u VIRTUAL_ENV %q' "$REPO/.venv/bin/piper-suite"
        printf ' %q' "${check_args[@]}"
        printf '\n'
    else
        env -u PYTHONPATH -u VIRTUAL_ENV "$REPO/.venv/bin/piper-suite" "${check_args[@]}"
    fi
fi

say "环境准备完成。下一步："
say "  1) source scripts/activate.sh"
say "  2) 按需修改 configs/machine.toml 后运行：piper-suite check config"
