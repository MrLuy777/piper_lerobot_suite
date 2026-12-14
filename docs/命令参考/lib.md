# `scripts/lib.sh`

`scripts/check/*.sh` 与 `scripts/run/*.sh` 共用的轻量 Shell 辅助库（不单独执行）。

- 提供 `REPO`、`say`、`die`、`need_uv`、`need_venv` 与 `run_suite`；
- `run_suite <subcommand> ...` 直接通过 `.venv/bin/piper-suite` 转发至 Python CLI，不再调用子进程读旧 `local.env` 或 `cameras.toml`。
