#!/usr/bin/env bash
# scripts/env.sh —— 被 scripts/*.sh source 的公共环境与工具函数。
#
# 不要直接执行本文件。它负责：
#   - 推导仓库根 REPO（不写死绝对路径）
#   - 设置 PIPER_* 默认值，再加载 configs/local.env 覆盖
#   - 提供 die / say / need_uv / need_venv / need_cmd / read_cameras / read_task
#   - 提供 env_help（各脚本 --help 的“配置与优先级”部分）
#
# 覆盖优先级：命令行参数 > configs/local.env > 本文件内置默认值。
# 说明：本文件通常被 scripts/*.sh source；调用者已 set -euo pipefail，这里保持一致，
# 保证直接执行 `scripts/env.sh --help` 时也不会静默吞错。
set -euo pipefail

# 仓库根：当前文件所在目录的上一级。脚本可在任意目录执行。
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

# ── 提示与失败 ─────────────────────────────────────────────────────────────

# say：打印一条带统一前缀的进度信息，走 stdout。
say() {
    printf '[piper] %s\n' "$*"
}

# die：打印可执行的错误信息（含下一步建议），走 stderr，并以非 0 退出。
# 用法：die "缺少某文件" "请先运行 uv sync"
die() {
    local message="$1"
    shift || true
    printf '[错误] %s\n' "$message" >&2
    local hint
    for hint in "$@"; do
        [[ -n "$hint" ]] && printf '       下一步：%s\n' "$hint" >&2
    done
    exit 1
}

# ── 依赖检查 ───────────────────────────────────────────────────────────────

# need_uv：确认 uv 在 PATH 中；没有则给出安装命令。
need_uv() {
    command -v uv >/dev/null 2>&1 ||
        die "未找到 uv 命令。" "安装 uv：curl -LsSf https://astral.sh/uv/install.sh | sh" "重新打开终端后运行：uv sync"
}

# need_venv：确认仓库根已有 uv sync 生成的 .venv；绝不替用户创建环境。
need_venv() {
    [[ -d "$REPO/.venv" ]] ||
        die "未找到 $REPO/.venv。" "请在仓库根运行：uv sync" "本脚本不会替你创建环境。"
    [[ -x "$REPO/.venv/bin/python" ]] ||
        die "$REPO/.venv 不完整（缺少 bin/python）。" "请在仓库根重新运行：uv sync"
}

# need_cmd：确认 .venv/bin 下存在指定的命令行入口（如 piper-collect）。
need_cmd() {
    local name="${1:?need_cmd 需要命令名}"
    [[ -x "$REPO/.venv/bin/$name" ]] ||
        die "未找到命令 $name（$REPO/.venv/bin/$name）。" "请先在仓库根运行：uv sync" "若仍缺失，检查 pyproject.toml 的依赖与 uv.lock 是否同步。"
}

# ── 配置加载 ───────────────────────────────────────────────────────────────

# 内置默认值（随后会被 configs/local.env 覆盖）。
PIPER_CAN="${PIPER_CAN:-can0}"
PIPER_DATA_DIR="${PIPER_DATA_DIR:-$REPO/../50_datasets}"
PIPER_FPS="${PIPER_FPS:-10}"
PIPER_TASK="${PIPER_TASK:-pickcube}"
PIPER_EPISODE_SECONDS="${PIPER_EPISODE_SECONDS:-20}"
PIPER_CAPTURES_DIR="${PIPER_CAPTURES_DIR:-$REPO/captures}"

# 本机配置（可选）：存在则覆盖上面的默认值。
# PIPER_SKIP_LOCAL_ENV=1 时跳过（scripts/check/software.sh 用它做与本机配置无关的自检）。
if [[ "${PIPER_SKIP_LOCAL_ENV:-0}" != "1" && -f "$REPO/configs/local.env" ]]; then
    if ! source "$REPO/configs/local.env"; then
        printf '[错误] configs/local.env 无法被 shell 解析。\n' >&2
        printf '       下一步：对照 configs/local.env.example 检查 KEY=VALUE、引号和注释；\n' >&2
        printf '              每行只写一个赋值，不要在行尾加分号或未加引号的空格。\n' >&2
        return 1 2>/dev/null || exit 1
    fi
fi

# 允许 local.env 把变量留空；留空时回退默认值。
PIPER_CAN="${PIPER_CAN:-can0}"
PIPER_DATA_DIR="${PIPER_DATA_DIR:-$REPO/../50_datasets}"
PIPER_FPS="${PIPER_FPS:-10}"
PIPER_TASK="${PIPER_TASK:-pickcube}"
PIPER_EPISODE_SECONDS="${PIPER_EPISODE_SECONDS:-20}"
PIPER_CAPTURES_DIR="${PIPER_CAPTURES_DIR:-$REPO/captures}"

# _env_abspath：把 local.env 中的相对路径按“仓库根”解析，而不是按当前目录。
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

# ── cameras.toml ───────────────────────────────────────────────────────────

# read_cameras：用 uv run python + tomllib 解析 configs/cameras.toml，
# 导出 CAM_EXT（外置相机路径）、CAM_WRI（腕部相机路径）以及
# CAM_WIDTH / CAM_HEIGHT / CAM_FPS（两个相机共用的取图参数）。
# 解析失败、字段缺失、设备节点不存在、两相机参数不一致都会给出人话提示。
# 传 --allow-missing 时，设备节点暂不存在只警告不失败（dry-run 用）。
read_cameras() {
    local allow_missing=0
    [[ "${1:-}" == "--allow-missing" ]] && allow_missing=1
    local cfg="$REPO/configs/cameras.toml"
    [[ -f "$cfg" ]] ||
        die "缺少相机配置 $cfg。" "先复制示例：cp configs/cameras.example.toml configs/cameras.toml" "再按示例注释填写 external / wrist 两段。"
    need_venv

    local out
    if ! out="$(
        uv run --no-sync python - "$cfg" "$allow_missing" <<'PY'
import shlex
import sys
import tomllib
from pathlib import Path

cfg = Path(sys.argv[1])
allow_missing = sys.argv[2] == "1"
try:
    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
except tomllib.TOMLDecodeError as exc:
    print(f"TOML 语法错误：{exc}", file=sys.stderr)
    raise SystemExit(2)
except OSError as exc:
    print(f"读取失败：{exc}", file=sys.stderr)
    raise SystemExit(2)

errors: list[str] = []
values: dict[str, tuple[str, int, int, int]] = {}

for section in ("external", "wrist"):
    block = data.get(section)
    if not isinstance(block, dict):
        errors.append(f"缺少 [{section}] 段")
        continue
    missing = [key for key in ("path", "width", "height", "fps") if key not in block]
    if missing:
        errors.append(f"[{section}] 缺少字段：{', '.join(missing)}")
        continue

    path = block["path"]
    if not isinstance(path, str) or not path.strip():
        errors.append(f"[{section}].path 必须是非空字符串")
        continue
    path = path.strip()
    if not Path(path).exists():
        message = (
            f"[{section}].path 指向的设备节点不存在：{path}"
            "（重新插拔相机后运行：ls -l /dev/v4l/by-id/）"
        )
        if allow_missing:
            print(f"警告：{message}；dry-run 继续。", file=sys.stderr)
        else:
            errors.append(message)

    numbers: list[int] = []
    for key in ("width", "height", "fps"):
        value = block[key]
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            errors.append(f"[{section}].{key} 必须是正整数，当前为 {value!r}")
            numbers.append(-1)
        else:
            numbers.append(value)
    values[section] = (path, numbers[0], numbers[1], numbers[2])

if not errors:
    external = values["external"]
    wrist = values["wrist"]
    for index, key in ((1, "width"), (2, "height"), (3, "fps")):
        if external[index] != wrist[index]:
            errors.append(
                f"external 与 wrist 的 {key} 不一致（{external[index]} != {wrist[index]}）；"
                "采集器只有一组 --width/--height/--camera-fps，请把两者改成同一模式"
            )

if errors:
    for error in errors:
        print(f"- {error}", file=sys.stderr)
    raise SystemExit(3)

external = values["external"]
wrist = values["wrist"]
print(f"CAM_EXT={shlex.quote(external[0])}")
print(f"CAM_WRI={shlex.quote(wrist[0])}")
print(f"CAM_WIDTH={external[1]}")
print(f"CAM_HEIGHT={external[2]}")
print(f"CAM_FPS={external[3]}")
PY
    )"; then
        die "读取 $cfg 失败（具体原因见上面的 Python 输出）。" "对照 configs/cameras.example.toml 修正字段。" "设备路径用：ls -l /dev/v4l/by-id/ 和 v4l2-ctl -d /dev/videoN --list-formats-ext 确认。"
    fi

    eval "$out"
    export CAM_EXT CAM_WRI CAM_WIDTH CAM_HEIGHT CAM_FPS
    say "相机配置：external=$CAM_EXT | wrist=$CAM_WRI | ${CAM_WIDTH}x${CAM_HEIGHT}@${CAM_FPS}fps"
}

# ── tasks.yaml ─────────────────────────────────────────────────────────────

# read_task：读取 configs/tasks.yaml 中指定任务，导出
# TASK_NAME / TASK_DESCRIPTION / TASK_EPISODE_SECONDS / TASK_REGIONS_CSV / TASK_NOTES。
# 任务不存在、YAML 语法错误、regions 为空都会给出可执行的提示。
read_task() {
    local name="${1:-}"
    [[ -n "$name" ]] || die "read_task 需要一个任务名。" "示例：read_task pickcube"
    local cfg="$REPO/configs/tasks.yaml"
    [[ -f "$cfg" ]] || die "缺少任务定义 $cfg。" "请确认仓库完整，或从版本库恢复该文件。"
    need_venv

    local out
    if ! out="$(
        uv run --no-sync python - "$cfg" "$name" <<'PY'
import shlex
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print(
        "当前环境缺少 PyYAML，无法解析 tasks.yaml。请在仓库根运行：uv sync",
        file=sys.stderr,
    )
    raise SystemExit(2)

cfg = Path(sys.argv[1])
name = sys.argv[2]
try:
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
except Exception as exc:
    print(f"YAML 语法错误：{exc}", file=sys.stderr)
    raise SystemExit(3)

if not isinstance(data, dict):
    print(f"{cfg} 顶层必须是映射（mapping）", file=sys.stderr)
    raise SystemExit(3)

tasks = data.get("tasks")
if not isinstance(tasks, dict) or not tasks:
    print(f"{cfg} 缺少非空的 tasks: 段", file=sys.stderr)
    raise SystemExit(3)

if name not in tasks:
    print(
        f"未知任务 {name!r}；{cfg} 中可用任务：{', '.join(tasks)}",
        file=sys.stderr,
    )
    raise SystemExit(4)

spec = tasks[name]
if not isinstance(spec, dict):
    print(f"tasks.{name} 必须是映射", file=sys.stderr)
    raise SystemExit(3)

description = spec.get("description") or name
if not isinstance(description, str) or not description.strip():
    print(f"tasks.{name}.description 必须是非空字符串", file=sys.stderr)
    raise SystemExit(3)

episode_seconds = spec.get("episode_seconds")
try:
    episode_value = float(episode_seconds)
except (TypeError, ValueError):
    print(f"tasks.{name}.episode_seconds 必须是正数，当前为 {episode_seconds!r}", file=sys.stderr)
    raise SystemExit(3)
if episode_value <= 0:
    print(f"tasks.{name}.episode_seconds 必须大于 0", file=sys.stderr)
    raise SystemExit(3)

regions = spec.get("regions")
if not isinstance(regions, list) or not regions:
    print(f"tasks.{name}.regions 必须是非空列表，例如 [left, center, right]", file=sys.stderr)
    raise SystemExit(3)
cleaned: list[str] = []
for region in regions:
    if not isinstance(region, str) or not region.strip():
        print(f"tasks.{name}.regions 的每一项都必须是非空字符串", file=sys.stderr)
        raise SystemExit(3)
    region = region.strip()
    if "," in region:
        print(f"tasks.{name}.regions 的项不能包含逗号：{region!r}", file=sys.stderr)
        raise SystemExit(3)
    cleaned.append(region)

notes = spec.get("notes") or ""
print(f"TASK_NAME={shlex.quote(name)}")
print(f"TASK_DESCRIPTION={shlex.quote(description.strip())}")
print(f"TASK_EPISODE_SECONDS={shlex.quote(str(episode_seconds))}")
print(f"TASK_REGIONS_CSV={shlex.quote(','.join(cleaned))}")
print(f"TASK_NOTES={shlex.quote(str(notes).strip())}")
PY
    )"; then
        die "读取 $cfg 失败（具体原因见上面的 Python 输出）。" "先修正 configs/tasks.yaml；可用任务名会在错误信息里列出。" "示例结构见文件顶部注释。"
    fi

    eval "$out"
    export TASK_NAME TASK_DESCRIPTION TASK_EPISODE_SECONDS TASK_REGIONS_CSV TASK_NOTES
}

# ── 测试 ───────────────────────────────────────────────────────────────────

# run_pytest：在隔离环境里跑 pytest（清空 PYTHONPATH、关闭插件自动加载）。
# 供 scripts/check/*.sh 调用；不要在仓库外直接使用。
run_pytest() {
    env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
        uv run --no-sync pytest "$@"
}

# ── 帮助 ───────────────────────────────────────────────────────────────────

# env_help：各 run 脚本 --help 的公共“配置与覆盖”部分。
env_help() {
    cat <<EOF
配置与覆盖（优先级：命令行参数 > configs/local.env > 内置默认值）
  当前仓库根：$REPO
  PIPER_CAN             CAN 接口名，默认 can0
  PIPER_DATA_DIR        数据归档父目录，默认 ../50_datasets（相对仓库根）
  PIPER_FPS             数据集采样率，默认 10（不是相机帧率）
  PIPER_TASK            默认任务键，默认 pickcube（必须在 configs/tasks.yaml 中）
  PIPER_EPISODE_SECONDS 默认单集秒数，默认 20
  PIPER_CAPTURES_DIR        本次采集暂存根，默认 captures（相对仓库根）
  configs/local.env     本机覆盖文件；由 configs/local.env.example 复制而来，已 gitignore
  configs/cameras.toml  相机路径与取图参数；由 configs/cameras.example.toml 复制而来，已 gitignore
  configs/tasks.yaml    任务名、描述、region 循环列表

环境准备（脚本不会代做）：
  uv sync               在仓库根创建/更新 .venv；所有命令都通过 uv run 调用
  CAN 与机械臂角色       需你自行配置；本仓脚本不会 enable/homing 或改 CAN 状态
EOF
}

# 直接执行时只给提示，不产生副作用。
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
        env_help
        exit 0
    fi
    printf '[提示] scripts/env.sh 由 scripts/*.sh source，不要直接执行。\n' >&2
    printf '       想看配置说明请运行：%s -h\n' "$0" >&2
    exit 1
fi
