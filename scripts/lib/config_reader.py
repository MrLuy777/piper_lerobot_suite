"""读取 configs/ 下的 TOML，向 stdout 输出 KEY=VALUE 供 shell 读取。

docs: docs/命令参考/lib.md

用法：
    config_reader.py cameras <cameras.toml> [--allow-missing]

退出码：0 成功；2 文件/语法错误；3 字段不合法。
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


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        return _error("用法：config_reader.py cameras <cameras.toml> [--allow-missing]", 2)

    command, *rest = argv
    if command == "cameras":
        if not rest:
            return _error("用法：config_reader.py cameras <cameras.toml> [--allow-missing]", 2)
        allow_missing = "--allow-missing" in rest[1:]
        return _read_cameras(Path(rest[0]), allow_missing)
    return _error(f"未知子命令：{command}", 2)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
