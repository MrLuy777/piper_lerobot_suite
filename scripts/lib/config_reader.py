"""读取 configs/ 下的 TOML/YAML，向 stdout 输出 KEY=VALUE 供 shell 读取。

docs: docs/命令参考/lib.md

用法：
    config_reader.py cameras <cameras.toml> [--allow-missing]
    config_reader.py task <tasks.yaml> <任务键>

退出码：0 成功；2 文件/语法错误；3 字段不合法；4 任务不存在。
"""

import sys
import tomllib
from pathlib import Path


def _error(message: str, code: int) -> int:
    print(message, file=sys.stderr)
    return code


def _read_cameras(path: Path, allow_missing: bool) -> int:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        return _error(f"TOML 语法错误：{exc}", 2)
    except OSError as exc:
        return _error(f"读取失败：{exc}", 2)

    errors: list[str] = []
    values: dict[str, tuple[str, int, int, int]] = {}

    for section in ("external", "wrist"):
        block = data.get(section)
        if not isinstance(block, dict):
            errors.append(f"缺少 [{section}] 段")
            continue
        missing = [key for key in ("path", "width", "height", "fps") if key not in block]
        if missing:
            errors.append(f"[{section}] 缺少字段：{', '.join(missing)}")
            continue

        path_value = block["path"]
        if not isinstance(path_value, str) or not path_value.strip():
            errors.append(f"[{section}].path 必须是非空字符串")
            continue
        path_value = path_value.strip()
        if not Path(path_value).exists():
            message = f"[{section}].path 指向的设备节点不存在：{path_value}"
            if allow_missing:
                print(f"警告：{message}；dry-run 继续。", file=sys.stderr)
            else:
                errors.append(message)

        numbers: list[int] = []
        for key in ("width", "height", "fps"):
            value = block[key]
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                errors.append(f"[{section}].{key} 必须是正整数，当前为 {value!r}")
                numbers.append(-1)
            else:
                numbers.append(value)
        values[section] = (path_value, numbers[0], numbers[1], numbers[2])

    if not errors:
        external = values["external"]
        wrist = values["wrist"]
        for index, key in ((1, "width"), (2, "height"), (3, "fps")):
            if external[index] != wrist[index]:
                errors.append(
                    f"external 与 wrist 的 {key} 不一致"
                    f"（{external[index]} != {wrist[index]}）"
                )

    if errors:
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 3

    external = values["external"]
    wrist = values["wrist"]
    print(f"CAM_EXT={external[0]}")
    print(f"CAM_WRI={wrist[0]}")
    print(f"CAM_WIDTH={external[1]}")
    print(f"CAM_HEIGHT={external[2]}")
    print(f"CAM_FPS={external[3]}")
    return 0


def _read_task(path: Path, name: str) -> int:
    try:
        import yaml
    except ImportError:
        return _error("当前环境缺少 PyYAML，无法解析 tasks.yaml", 2)

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 任何解析错误都转成退出码 3
        return _error(f"YAML 语法错误：{exc}", 3)

    if not isinstance(data, dict):
        return _error(f"{path} 顶层必须是映射（mapping）", 3)

    tasks = data.get("tasks")
    if not isinstance(tasks, dict) or not tasks:
        return _error(f"{path} 缺少非空的 tasks: 段", 3)
    if name not in tasks:
        return _error(f"未知任务 {name!r}；可用任务：{', '.join(tasks)}", 4)

    spec = tasks[name]
    if not isinstance(spec, dict):
        return _error(f"tasks.{name} 必须是映射", 3)

    description = spec.get("description") or name
    if not isinstance(description, str) or not description.strip():
        return _error(f"tasks.{name}.description 必须是非空字符串", 3)

    episode_seconds = spec.get("episode_seconds")
    try:
        episode_value = float(episode_seconds)
    except (TypeError, ValueError):
        return _error(f"tasks.{name}.episode_seconds 必须是正数，当前为 {episode_seconds!r}", 3)
    if episode_value <= 0:
        return _error(f"tasks.{name}.episode_seconds 必须大于 0", 3)

    regions = spec.get("regions")
    if not isinstance(regions, list) or not regions:
        return _error(f"tasks.{name}.regions 必须是非空列表，例如 [left, center, right]", 3)
    cleaned: list[str] = []
    for region in regions:
        if not isinstance(region, str) or not region.strip():
            return _error(f"tasks.{name}.regions 的每一项都必须是非空字符串", 3)
        region = region.strip()
        if "," in region:
            return _error(f"tasks.{name}.regions 的项不能包含逗号：{region!r}", 3)
        cleaned.append(region)

    notes = spec.get("notes") or ""
    print(f"TASK_NAME={name}")
    print(f"TASK_DESCRIPTION={description.strip()}")
    print(f"TASK_EPISODE_SECONDS={episode_seconds}")
    print(f"TASK_REGIONS_CSV={','.join(cleaned)}")
    print(f"TASK_NOTES={str(notes).strip()}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        return _error("用法：config_reader.py cameras|task <配置文件> [参数]", 2)

    command, *rest = argv
    if command == "cameras":
        if not rest:
            return _error("用法：config_reader.py cameras <cameras.toml> [--allow-missing]", 2)
        allow_missing = "--allow-missing" in rest[1:]
        return _read_cameras(Path(rest[0]), allow_missing)
    if command == "task":
        if len(rest) < 2:
            return _error("用法：config_reader.py task <tasks.yaml> <任务键>", 2)
        return _read_task(Path(rest[0]), rest[1])
    return _error(f"未知子命令：{command}", 2)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
