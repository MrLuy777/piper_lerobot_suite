# `piper-suite data record`（`scripts/run/record.sh`）

基于 LeRobot 原生 `record_loop` 的遥操采集：`PiperLeader`（`Teleoperator`，读主臂控制帧）+ 被动跟随的 `PiperFollower`（`Robot`，不向 CAN 写任何帧，主从由硬件联动）。产出标准 3 路数据集，并将质量遥测写入 `meta/piper_quality.json`。

## 用法

```bash
piper-suite data record \
  --task <任务短名> \
  --layout-id <布局标识> \
  --goal-region <left|center|right> \
  [--episodes N] [--episode-seconds S] [--reset-seconds S] [--fps N] \
  [--preview | --no-preview] [--display-data] [--dry-run]
```

- 本机硬件、默认 `fps` / `episodes` / `episode_seconds` 与 `captures_dir` 读取自 `configs/machine.toml`；
- 如需每集指定不同区域，改用 `--goal-sequence left,center,right`（长度须等于 `--episodes`）；
- 流程与 `lerobot-record` 一致：录制 → 复位时段（`--reset-seconds`，默认 10 s，不写数据）→ 自动保存；
- 键盘（lerobot 原生）：`→`/`n` 提前结束本集或跳过复位，`←`/`r` 重录，`Esc`/`q` 停止；
- 实时预览：检测到显示器时自动弹出 OpenCV 窗口（`--no-preview` 关闭，`--preview` 强制）；`--display-data` 使用 lerobot 原生 rerun（需 `uv sync --extra viz`）；
- 加 `--dry-run` 只打印计划 JSON 不写文件、不开硬件。

## 退出码

- `0`：全部集保存成功
- `3`：保存集数不足或参数不合法
- `1`：硬件打开或采集通信异常
