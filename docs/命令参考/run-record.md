# `piper-suite data record`（`scripts/run/record.sh`）

基于 LeRobot 原生 `record_loop` 的遥操采集：`PiperLeader`（`Teleoperator`，读主臂控制帧）+ 被动跟随的 `PiperFollower`（`Robot`，不向 CAN 写任何帧，主从由硬件联动）。产出标准 3 路数据集，并将质量遥测写入 `meta/piper_quality.json`。

## 用法

```bash
piper-suite data record \
  --task "Pick up the red cube and place it in the center box" \
  --data-task-name <归档短名> \
  --layout-id <布局标识> \
  --goal-region <left|center|right> \
  [--episodes N] [--episode-seconds S] [--reset-seconds S] [--fps N] \
  [--no-confirm] [--display-data | --no-display-data] [--preview | --no-preview] [--dry-run]
```

- `--task`：写入 LeRobot 数据集每帧 `task` 字段的自然语言指令（SmolVLA 训练与推理直接读取该字段）；若 `--task` 本身不含空格/特殊字符（如旧写法 `--task pickcube`），可省略 `--data-task-name`；
- `--data-task-name`：仅用于暂存/归档磁盘目录与 `repo_id` 的任务短名（只允许字母、数字、下划线、点与连字符）；
- 本机硬件、默认 `fps` / `episodes` / `episode_seconds` 与 `captures_dir` 读取自 `configs/machine.toml`；
- 如需每集指定不同区域，改用 `--goal-sequence left,center,right`（长度须等于 `--episodes`）；
- 流程：采集前确认（`n` 开始 / `q` 停止，期间 Rerun 持续推流）→ 录制（`n` 结束 / `r` 重录 / `q` 停止）→ 采完确认（`s` 采用保存 / `r` 丢弃重录 / `q` 放弃并停止）；传 `--no-confirm` 或 `--reset-seconds N` 可切换自动/定时复位节奏；
- 在 X11 桌面下由 `pynput` 全局监听按键，焦点留在 Rerun 窗口即可直接按键，无需切回终端；
- 实时可视化：检测到显示器时**默认弹出 LeRobot 原生 Rerun 窗口**（`--no-display-data` 关闭，`--display-data` 强制开启，依赖随 `uv sync` 安装）；备选 OpenCV 拼帧窗口默认关闭（可传 `--preview` 开启）；
- 加 `--dry-run` 只打印计划 JSON 不写文件、不开硬件。

## 退出码

- `0`：全部集保存成功
- `3`：保存集数不足或参数不合法
- `1`：硬件打开或采集通信异常
