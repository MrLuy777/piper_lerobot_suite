# `scripts/activate.sh`

进入项目开发环境：`source scripts/activate.sh`。

- 清空 `PYTHONPATH`，避免 ROS 或全局环境污染；
- 若检测到外部 `VIRTUAL_ENV`，从 `PATH` 中移除并取消；
- 设置 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`，防止全局 pytest 插件误加载；
- 将本仓 `.venv/bin` 前置到 `PATH`，可直接使用 `piper-suite --help`。
