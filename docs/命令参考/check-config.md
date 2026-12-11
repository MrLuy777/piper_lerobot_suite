# check/config.sh

配置自检。脚本：[scripts/check/config.sh](../../scripts/check/config.sh)

## 用途

检查 `uv`、`.venv`、`configs/local.env`、`configs/cameras.toml` 是否就绪，并跑配置层用例。
只检查、只提示，不创建环境、不配 CAN、不打开相机。

## 用法

```bash
scripts/check/config.sh
scripts/check/config.sh --help
```

## 选项

| 选项 | 说明 |
|---|---|
| `-h, --help` | 显示帮助并退出 |

## 输出约定

| 标记 | 含义 | 是否影响退出码 |
|---|---|---|
| `PASS` | 该项就绪 | 否 |
| `TODO` | 配置缺失，可稍后补齐 | 否（仍返回 0） |
| `FAIL` | 环境项失败 | 是（返回 1） |

## 检查项

| # | 检查 | 缺失时 |
|---|---|---|
| 1 | `uv` 在 `PATH` | `FAIL` |
| 2 | `.venv` 含 `bin/python` | `FAIL` |
| 3 | `configs/local.env` 存在 | `TODO` |
| 4 | `configs/cameras.toml` 存在 | `TODO` |
| 5 | `piper-collect --help` 可执行 | 打印 `INFO` |
| 6 | `tests/test_03_config.py` 通过 | 直接失败 |

## 退出码

| 码 | 含义 |
|---|---|
| 0 | `uv`/`.venv` 就绪（可能有 `TODO`） |
| 1 | 环境项失败或配置层用例未通过 |

## 示例

```bash
cp configs/local.env.example configs/local.env
cp configs/cameras.example.toml configs/cameras.toml
scripts/check/config.sh
```

## 失败处理

- `[1]`/`[2]` → `uv sync`；
- `[3]` → 复制 `configs/local.env.example` 并按本机情况填写；
- `[4]` → 复制 `configs/cameras.example.toml`，按 [03_硬件信息](../00_环境配置/03_硬件信息.md) 第 5 步选 by-id / by-path 填 `path`；
- `[6]` → 示例配置的 schema 被改坏，对照 `tests/test_03_config.py` 修。

## 所属步骤

[00_环境配置/03_硬件信息](../00_环境配置/03_硬件信息.md)
