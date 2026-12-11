"""读取本仓数据集的 meta，输出 shell 可用的 KEY=VALUE。

docs: docs/命令参考/lib.md

用法：
    dataset_meta.py <数据集根>

读取 meta/piper_collection.json（本仓写的采集自述）与 meta/info.json（LeRobot 元数据）。
task / layout_id 以数据集自述为准，不从目录名猜——目录名现在带布局后缀。
退出码：0 成功；2 读文件失败；3 字段缺失或类型不对。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _fail(message: str, code: int) -> int:
    print(message, file=sys.stderr)
    return code


def _read_json(path: Path) -> dict:
    if not path.is_file():
        raise ValueError(f"缺少 {path.name}：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} 顶层必须是对象")
    return data


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        return _fail("用法：dataset_meta.py <数据集根>", 2)

    root = Path(argv[0]).expanduser()
    try:
        info = _read_json(root / "meta" / "info.json")
        spec = _read_json(root / "meta" / "piper_collection.json")
    except (OSError, ValueError) as exc:
        return _fail(f"[错误] {exc}", 3)

    task = str(spec.get("task") or "").strip()
    layout = str(spec.get("layout_id") or "").strip()
    if not task:
        return _fail(f"[错误] {root}/meta/piper_collection.json 缺少 task", 3)

    print(f"META_TASK={task}")
    print(f"META_LAYOUT_ID={layout}")
    print(f"META_EPISODES={info.get('total_episodes', '')}")
    print(f"META_FRAMES={info.get('total_frames', '')}")
    print(f"META_SCHEMA={info.get('codebase_version', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
