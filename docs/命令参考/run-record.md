# run/record.sh

采集示范数据。脚本：[scripts/run/record.sh](../../scripts/run/record.sh)

## 用途

从 `configs/local.env` 读本批次的四个变量（`PIPER_TASK` / `PIPER_GOAL_REGION` /
`PIPER_LAYOUT_ID` / `PIPER_EPISODES`），生成数据集根、repo-id、goal-sequence，
打印完整命令、**要求手打批次名确认**后调用 `piper-collect record`。只读采集，不使能、不回零。
没有任务登记文件：批次参数的唯一来源是 `configs/local.env`，命令行只用于临时覆盖。

## 用法

```bash
scripts/run/record.sh                      # 完全按 configs/local.env 采
scripts/run/record.sh --dry-run            # 只看解析结果，不碰相机和 CAN
scripts/run/record.sh --preview            # 带预览窗采
scripts/run/record.sh --episodes 2         # 冒烟：只采 2 集
```

## 选项

| 选项 | 说明 |
|---|---|
| `--task <短名>` | 暂存目录名 + repo-id + 数据集 `task` 文本，默认 `PIPER_TASK`；只允许字母、数字、`_`、`.`、`-` |
| `--goal-region <区域>` | → `goal_region`，默认 `PIPER_GOAL_REGION`；`left`/`center`/`right`，整批同一值 |
| `--layout-id <名称>` | → `layout_id`，默认 `PIPER_LAYOUT_ID` |
| `--episodes <N>` | 集数，默认 `PIPER_EPISODES`；必须是正整数 |
| `--seconds <秒>` | 每集固定录制时长，默认 `PIPER_EPISODE_SECONDS` |

四个批次变量的默认值都来自 `configs/local.env`；`PIPER_GOAL_REGION` 与 `PIPER_LAYOUT_ID`
没有内置默认值，缺了直接报错——它们写错不会让采集失败，只会让标注失真。
| `--can <名称>` | CAN 接口，默认 `PIPER_CAN` |
| `--dry-run` | 只打印解析后的采集计划：不打开相机、不创建数据集根 |
| `--preview` | 采集时打开两路预览窗口（会独占相机） |
| `-h, --help` | 显示帮助并退出 |

## 自动生成

| 项 | 规则 |
|---|---|
| 数据集根 | `<PIPER_CAPTURES_DIR>/<YYYYMMDD_HHMM>_<task>`；同一分钟内重复运行时追加 `_s2`、`_s3` |
| repo-id | `local/<task>_<YYYYMMDD>` |
| goal-sequence | `--goal-region` 重复补齐，条目数严格等于 `--episodes` |
| task 标签 | 同 `--task`（ACT 不读语言，`task` 只是标注） |

`success` 不在这里：采集器把它固定写成 `true`，本脚本不接受该参数（见[VENDOR](../../VENDOR.md) 的 vendored 约束）。失败示范按 `r` 重录，不落盘。

region 只接受 `left` / `center` / `right`。

## 采集约束

- 开机前要求**手打批次名**确认（`--dry-run` 除外）：批次参数来自配置文件，按回车容易点过头；
- 每集开始前先小幅带动主臂和夹爪，让 leader 产生控制帧；
- 录制中 `[s]ave` / `[r]edo` / `[q]uit`，只有 `s` 会写入数据集；
- 按 Ctrl+C 丢弃当前集；数据集根创建后不要复用。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 采满 `--episodes` 集；dry-run 成功；或用户取消（未启动） |
| 3 | 采集提前结束，保存集数少于 `--episodes` |
| 1 | 参数/配置/依赖问题（启动前拒绝） |
| 其它 | `piper-collect` 的原始退出码，原样透传 |

## 失败处理

- 任务名不合法 → `--task` 只允许字母、数字、`_`、`.`、`-`；中文不能进这个参数；
- `缺少目标区域` / `缺少布局标识` → `configs/local.env` 里漏了 `PIPER_GOAL_REGION` 或 `PIPER_LAYOUT_ID`；
- `批次名不匹配` → 手打的确认名与 `PIPER_TASK` 不一致，脚本按设计拒绝启动；
- 相机路径无效 → 见 [check-config](check-config.md)；
- 采集中断 → 已保存的集仍在 root 下，重跑脚本会得到新的 root（同一分钟内追加 `_s2`）。

## 所属步骤

[01_数据采集/03_正式采集](../01_数据采集/03_正式采集.md)
