# run/record.sh

采集示范数据。脚本：[scripts/run/record.sh](../../scripts/run/record.sh)

## 用途

按 `configs/tasks.yaml` 解析任务与 region，自动生成数据集根、repo-id、goal-sequence，
打印完整命令并确认后调用 `piper-collect record`。只读采集，不使能、不回零。

## 用法

```bash
scripts/run/record.sh --episodes 3
scripts/run/record.sh --episodes 10 --seconds 30 --preview
scripts/run/record.sh --task pickcube --episodes 2 --region-list left,right --dry-run
```

## 选项

| 选项 | 说明 |
|---|---|
| `--task <名称>` | `tasks.yaml` 中的任务键，默认 `PIPER_TASK`；数据集 task 标签取该任务的 `description` |
| `--episodes <N>` | 集数，默认 3；必须是正整数 |
| `--seconds <秒>` | 每集固定录制时长，默认 `PIPER_EPISODE_SECONDS` |
| `--region-list <列表>` | 逗号分隔的目标区域，默认取 `tasks.yaml` 的 `regions`；不足时循环补齐 |
| `--can <名称>` | CAN 接口，默认 `PIPER_CAN` |
| `--dry-run` | 只打印解析后的采集计划：不打开相机、不创建数据集根 |
| `--preview` | 采集时打开两路预览窗口（会独占相机） |
| `-h, --help` | 显示帮助并退出 |

## 自动生成

| 项 | 规则 |
|---|---|
| 数据集根 | `<PIPER_CAPTURES_DIR>/<YYYYMMDD_HHMM>_<task>_s<N>`，同名已存在则 N 递增 |
| repo-id | `local/<task>_<YYYYMMDD>` |
| goal-sequence | region 列表循环补齐，条目数严格等于 `--episodes` |
| task 标签 | 任务的 `description`，缺省用键名 |

region 只接受 `left` / `center` / `right`。

## 采集约束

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

- 任务名不合法 → 确认 `tasks.yaml` 的键，只允许字母、数字、`_`、`.`、`-`；
- `region 列表为空` → 填 `tasks.yaml` 的 `regions` 或用 `--region-list`；
- 相机路径无效 → 见 [check-config](check-config.md)；
- 采集中断 → 已保存的集仍在 root 下，重新采集会自动使用新的 `s<N>`。

## 所属步骤

[01_数据采集/03_正式采集](../01_数据采集/03_正式采集.md)
