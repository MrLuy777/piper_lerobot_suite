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
| `PIPER_TASK` | `pickcube` | 本批任务短名，同时进目录名、repo-id 与数据集 task 文本 |
| `PIPER_GOAL_REGION` | 无（缺了报错） | 本批目标区域，`left`/`center`/`right` |
| `PIPER_LAYOUT_ID` | 无（缺了报错） | 本批布局标识，写进 `layout_id` |
| `PIPER_EPISODES` | `3` | 本批集数 |
| `PIPER_EPISODE_SECONDS` | `20` | 默认单集秒数 |
| `PIPER_CAPTURES_DIR` | `captures`（相对仓库根） | 本次采集暂存根 |

相对路径一律以**仓库根**为基准，不是当前 shell 目录。`configs/local.env` 可以只写部分键，
值留空时回退默认值——但 `PIPER_GOAL_REGION` / `PIPER_LAYOUT_ID` 没有内置默认值，缺了会由
`run/record.sh` 报错退出（这两个字段写错不会让采集失败，只会让标注失真）。
`PIPER_SKIP_LOCAL_ENV=1` 时完全跳过该文件（自检脚本用）。

## 函数

| 函数 | 说明 |
|---|---|
| `say` | 打印 `[piper]` 前缀的进度信息 |
| `die <消息>` | 打印 `[错误]` 并以 1 退出 |
| `need_uv` / `need_venv` / `need_cmd <名>` | 检查 uv、`.venv`、`.venv/bin/<名>` |
| `read_cameras [--allow-missing]` | 读取 `configs/cameras.toml`，导出 `CAM_*` |
| `run_pytest [参数]` | 清空 `PYTHONPATH`、关闭插件自动加载后跑 pytest |

## configs 读取

`read_cameras` 调用 [scripts/lib/config_reader.py](../../scripts/lib/config_reader.py)，
stdout 为 `KEY=VALUE`，shell 按白名单赋值（不 eval）。

- `cameras.toml`：必须有 `[external]` / `[wrist]` 两段和 `path`、`width`、`height`、`fps`；
  两段的 `width/height/fps` 必须一致（采集器只有一组取图参数）。

[scripts/lib/dataset_meta.py](../../scripts/lib/dataset_meta.py) 走另一条路：读数据集自己的
`meta/piper_collection.json` 与 `meta/info.json`，输出 `META_TASK` / `META_LAYOUT_ID` /
`META_EPISODES` / `META_FRAMES` / `META_SCHEMA`。归档时任务名以它为准，不从目录名猜。

`config_reader.py` 退出码：`0` 成功、`2` 文件或语法错误、`3` 字段不合法。

## 示例

```bash
source scripts/lib.sh
read_cameras            # 设备节点必须存在
printf '%s\n' "$CAM_WIDTH"
```

## 失败处理

- 缺少 `.venv` → 在仓库根运行 `uv sync`；
- `local.env 无法被 shell 解析` → 每行只写一个 `KEY=VALUE`；行内注释写成 `KEY=值  # 说明`，
  `#` 前必须留空格，否则会被当成值的一部分；
- `配置读取返回未知键` → `config_reader.py` 与 `lib.sh` 的白名单不同步，属于本仓 bug。

## 所属步骤

全部。配置事实见 [00_环境配置/03_硬件信息](../00_环境配置/03_硬件信息.md)。
