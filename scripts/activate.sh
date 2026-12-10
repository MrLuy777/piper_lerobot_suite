#!/usr/bin/env bash
# scripts/activate.sh —— 进入本项目工作环境的唯一入口（必须 source，不能直接执行）。
#
#   source scripts/activate.sh
#
# 它做四件事，目的都是让“用户机器上原本的 Python 环境”不再影响本仓：
#   1. 清空 PYTHONPATH（典型来源：~/.bashrc 里 source 了 ROS setup.bash，
#      会把 /opt/ros/<distro>/lib/python3.X/site-packages 塞进来，导致 pytest 自动
#      加载 ROS 的 pytest 插件、也可能让解释器导入到别的发行版编译的扩展）；
#   2. 若当前激活的是**别的** venv（例如另一个项目），把它从 PATH 移除并取消 VIRTUAL_ENV，
#      避免 uv 报 "does not match the project environment" 或误用旧 venv 的解释器；
#   3. 关闭 pytest 的第三方插件自动加载（本仓测试不需要任何外部 pytest 插件）；
#   4. 把本仓 .venv/bin 前置到 PATH，并加载 scripts/env.sh 的 PIPER_* 变量与工具函数。
#
# 退出时不会自动恢复原环境；开新 shell 即恢复。

_REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

# 1) 清空 PYTHONPATH
if [[ -n "${PYTHONPATH:-}" ]]; then
    echo "[env] 清空 PYTHONPATH（原值：$PYTHONPATH）" >&2
    unset PYTHONPATH
fi

# 2) 处理外部 venv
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
    unset VIRTUAL_ENV
    unset _old_bin _new_path _parts _p
fi

# 3) pytest 插件隔离
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1

# 4) 本仓 .venv 前置
case ":${PATH}:" in
    *":$_REPO/.venv/bin:"*) ;;
    *) export PATH="$_REPO/.venv/bin:$PATH" ;;
esac

# 5) 加载项目变量与工具函数
# shellcheck disable=SC1091
source "$_REPO/scripts/env.sh"

# 6) 状态提示
if [[ -x "$_REPO/.venv/bin/python" ]]; then
    echo "[env] repo=$_REPO"
    echo "[env] python=$("$_REPO/.venv/bin/python" -V 2>&1)  lerobot=$("$_REPO/.venv/bin/python" -c 'import lerobot; print(lerobot.__version__)' 2>/dev/null || echo '未安装')"
    echo "[env] 就绪。下一步：scripts/check/software.sh  或  scripts/check/config.sh"
else
    echo "[env] repo=$_REPO"
    echo "[env] 尚未创建 .venv。下一步：uv sync" >&2
fi

unset _REPO
