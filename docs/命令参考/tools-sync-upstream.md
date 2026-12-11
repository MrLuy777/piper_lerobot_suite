# tools/sync_upstream.sh

同步 vendored 上游。脚本：[scripts/tools/sync_upstream.sh](../../scripts/tools/sync_upstream.sh)

## 用途

维护者工具：对比本仓 `src/piper_collect` 与上游 `piper_collection`。默认只 `diff`，
加 `--apply` 才复制上游源码与回归测试。

## 用法

```bash
scripts/tools/sync_upstream.sh [上游目录] [--apply]
```

## 选项

| 选项 | 说明 |
|---|---|
| `<上游目录>` | 上游仓库根（含 `piper_collect/`），也可直接指到 `.../piper_collect`；省略时用脚本内默认值 |
| `--apply` | 采纳上游：复制 7 个源文件与 2 个回归测试到本仓 |
| `-h, --help` | 显示帮助并退出 |

默认上游路径是维护者本机值，写在脚本的 `DEFAULT_UPSTREAM`。

## 行为

| 模式 | 动作 | 输出 |
|---|---|---|
| 默认 | `diff -ru`（忽略 `__pycache__`、`*.pyc`） | 差异走 stdout，状态走 stderr |
| `--apply` | 复制 `core/camera/dataset/cli/check/__main__/__init__`，补回 `__init__.py` 的三行版本常量；若上游有 `tests/` 也同步两个测试 | 每个被复制的文件一行 |

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 对比完成（有差异也是 0）；或 `--apply` 复制完成 |
| 1 | 路径/参数/文件缺失 |
| 2 | `diff` 自身失败 |

## 示例

```bash
scripts/tools/sync_upstream.sh
scripts/tools/sync_upstream.sh /path/to/piper-collection --apply
```

## 失败处理

- `上游目录不可用` → 确认目录含 `piper_collect/`，或显式传入路径；
- `上游缺少文件` → 上游版本不完整，不要用 `--apply` 覆盖；
- 采纳后 → 更新 [VENDOR.md](../../VENDOR.md) 的本地改动表，并跑回归测试（不需要硬件）。

## 所属步骤

维护工具，不属于四个阶段；背景见 [VENDOR.md](../../VENDOR.md)。
