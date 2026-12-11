# lib.sh

公共库，被 `scripts/*.sh` source，不单独执行。脚本：[scripts/lib.sh](../../scripts/lib.sh)

## 用途

提供仓库根、`PIPER_*` 默认值与加载、错误输出、依赖检查、`configs/` 读取、pytest 隔离。

## 配置项

覆盖优先级：**命令行参数 > `configs/local.env` > 内置默认值**。

| 变量 | 默认值 | 含义 |
|---|---|---|
| `PIPER_CAN` | `can0` | CAN 接口名 |
| `PIPER_DATA_DIR` | `../50_datasets`（相对仓库根） | 归档父目录 |
| `PIPER_FPS` | `10` | 数据集采样率（不是相机帧率） |
| `PIPER_TASK` | `pickcube` | 默认任务键，必须在 `configs/tasks.yaml` 中 |
| `PIPER_EPISODE_SECONDS` | `20` | 默认单集秒数 |
| `PIPER_CAPTURES_DIR` | `captures`（相对仓库根） | 本次采集暂存根 |

相对路径一律以**仓库根**为基准，不是当前 shell 目录。`configs/local.env` 可以只写部分键，
值留空时回退默认值；`PIPER_SKIP_LOCAL_ENV=1` 时完全跳过该文件（自检脚本用）。

## 函数

| 函数 | 说明 |
|---|---|
| `say` | 打印 `[piper]` 前缀的进度信息 |
| `die <消息>` | 打印 `[错误]` 并以 1 退出 |
| `need_uv` / `need_venv` / `need_cmd <名>` | 检查 uv、`.venv`、`.venv/bin/<名>` |
| `read_cameras [--allow-missing]` | 读取 `configs/cameras.toml`，导出 `CAM_*` |
| `read_task <名称>` | 读取 `configs/tasks.yaml`，导出 `TASK_*` |
| `run_pytest [参数]` | 清空 `PYTHONPATH`、关闭插件自动加载后跑 pytest |

## configs 读取

`read_cameras` / `read_task` 调用 [scripts/lib/config_reader.py](../../scripts/lib/config_reader.py)，
stdout 为 `KEY=VALUE`，shell 按白名单赋值（不 eval）。

- `cameras.toml`：必须有 `[external]` / `[wrist]` 两段和 `path`、`width`、`height`、`fps`；
  两段的 `width/height/fps` 必须一致（采集器只有一组取图参数）。
- `tasks.yaml`：`tasks.<键>` 必须有 `description`、`episode_seconds`、`regions`；
  `regions` 只接受 `left/center/right`。

`config_reader.py` 退出码：`0` 成功、`2` 文件或语法错误、`3` 字段不合法、`4` 任务不存在。

## 示例

```bash
source scripts/lib.sh
read_cameras            # 设备节点必须存在
read_task pickcube
printf '%s\n' "$TASK_DESCRIPTION"
```

## 失败处理

- 缺少 `.venv` → 在仓库根运行 `uv sync`；
- `local.env 无法被 shell 解析` → 每行只写一个 `KEY=VALUE`，不要有分号或未加引号的空格；
- `配置读取返回未知键` → `config_reader.py` 与 `lib.sh` 的白名单不同步，属于本仓 bug。

## 所属步骤

全部。配置事实见 [00_环境配置/03_硬件信息](../00_环境配置/03_硬件信息.md)。
