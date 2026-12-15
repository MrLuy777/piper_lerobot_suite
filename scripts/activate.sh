#!/usr/bin/env bash
# docs: docs/命令参考/activate.md
# 进入项目环境：清空 PYTHONPATH、取消外部 venv、关闭 pytest 插件自动加载、前置本仓 .venv/bin。
# 注意：本脚本供交互式 shell 通过 `source` 执行，严禁设置 `set -euo pipefail`，
# 否则后续任意返回非 0 的命令（如检查脚本失败）都会直接退出用户终端。

_REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

if [[ -n "${PYTHONPATH:-}" ]]; then
    echo "[env] 清空 PYTHONPATH（原值：$PYTHONPATH）" >&2
    unset PYTHONPATH
fi

if [[ -n "${VIRTUAL_ENV:-}" && "${VIRTUAL_ENV}" != "$_REPO/.venv" ]]; then
    echo "[env] 取消外部虚拟环境 VIRTUAL_ENV=$VIRTUAL_ENV" >&2
    _old_bin="$VIRTUAL_ENV/bin"
    _new_path=""
    IFS=':' read -r -a _parts <<<"$PATH"
    for _p in "${_parts[@]}"; do
        [[ "$_p" == "$_old_bin" ]] && continue
        _new_path="${_new_path:+$_new_path:}$_p"
    done
    export PATH="$_new_path"
    unset VIRTUAL_ENV _old_bin _new_path _parts _p
fi

export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1

case ":${PATH}:" in
    *":$_REPO/.venv/bin:"*) ;;
    *) export PATH="$_REPO/.venv/bin:$PATH" ;;
esac

# shellcheck disable=SC1091
source "$_REPO/scripts/lib.sh"

echo "[env] repo=$_REPO"
if [[ -x "$_REPO/.venv/bin/python" ]]; then
    echo "[env] python=$("$_REPO/.venv/bin/python" -V 2>&1)  lerobot=$("$_REPO/.venv/bin/python" -c 'import lerobot; print(lerobot.__version__)' 2>/dev/null || echo '未安装')"
    echo "[env] 环境就绪（主入口：piper-suite --help）"
else
    echo "[env] 尚未创建 .venv（需要 uv sync）" >&2
fi

unset _REPO
