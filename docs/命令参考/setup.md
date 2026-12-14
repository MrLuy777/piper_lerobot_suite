# `scripts/setup.sh`

一键初始化开发与真机运行环境（系统工具链 + Python 3.11 `.venv` + 配置模板 + 自检）。

## 用法

```bash
bash scripts/setup.sh               # 自动识别 GPU/CPU 并按需 apt 安装系统工具
bash scripts/setup.sh --preview     # 额外安装 opencv-python 以支持 --preview 预览窗
bash scripts/setup.sh --cpu         # 无 GPU / CI 机器强制使用 CPU PyTorch
bash scripts/setup.sh --dry-run     # 只打印计划与命令，不做实际安装
```

## 执行步骤

1. **按需安装系统工具**：检测 `ip`、`candump`、`v4l2-ctl`、`ffmpeg`；仅当存在缺失且未传 `--no-apt` 时调用 `sudo apt-get install -y iproute2 can-utils v4l-utils ffmpeg`；
2. **定位或安装 `uv` 并同步依赖**：清空外部 `PYTHONPATH` / `VIRTUAL_ENV` 后执行 `uv sync --extra <cuda|cpu>`（检测到 `nvidia-smi` 可用时自动选 `cuda`，否则选 `cpu`）；传 `--preview` 时追加 `--extra preview`；
3. **初始化配置模板**：若 `configs/machine.toml` 不存在，从 [configs/machine.example.toml](../../configs/machine.example.toml) 复制一份（已存在则保留）；
4. **严格自检**：执行 `piper-suite check env --strict-tools`（若传 `--no-apt` 则不加 `--strict-tools`），确认环境全绿。

## 选项

| 选项 | 说明 |
|---|---|
| `--cuda` / `--cpu` | 强制指定 PyTorch 后端（默认根据 `nvidia-smi` 自动判定） |
| `--preview` | 加装 `preview` extra（用于 `piper-suite data record --preview` 弹窗预览） |
| `--no-apt` | 跳过 `apt` 系统包安装（无 `sudo` 权限或离线同步 Python 依赖时使用） |
| `--skip-check` | 同步完成后跳过 `piper-suite check env` |
| `--dry-run` | 仅打印将执行的步骤，不修改系统与 `.venv` |
| `-h, --help` | 显示帮助并退出 |

## 退出码

- `0`：准备与自检全部通过（或 `--dry-run` / `--help` 完成）
- `1`：缺少 `apt-get`/`uv`/`curl`、包安装失败或 `check env` 未通过

## 所属步骤

[00_环境配置/01_软件环境](../00_环境配置/01_软件环境.md)
