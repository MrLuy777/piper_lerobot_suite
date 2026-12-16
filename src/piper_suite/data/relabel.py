"""Copy an existing Piper LeRobot dataset and relabel its task instruction."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from pathlib import Path

from piper_suite.data.collect import DATA_TASK_NAME_RE, resolve_data_task_name
from piper_suite.data.validate import validate_dataset
from piper_suite.errors import RuntimeFailure, ValidationError


def _read_json(path: Path) -> dict:
    if not path.is_file():
        raise ValidationError(f"缺少 {path.name}：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"无法读取 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"{path} 顶层必须是 JSON 对象")
    return data


def _update_collection_spec(
    meta_dir: Path,
    *,
    src_root: Path,
    out_root: Path,
    task: str,
    data_task_name: str,
    repo_id: str,
) -> None:
    spec_path = meta_dir / "piper_collection.json"
    spec = _read_json(spec_path)
    spec["root"] = str(out_root)
    spec["repo_id"] = repo_id
    spec["task"] = task
    spec["data_task_name"] = data_task_name
    spec["relabeled_from"] = str(src_root)
    spec["relabeled_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _update_episode_annotations(
    meta_dir: Path,
    *,
    task: str,
    data_task_name: str,
) -> None:
    path = meta_dir / "piper_episodes.jsonl"
    if not path.is_file():
        raise ValidationError(f"缺少 {path}")
    updated_lines: list[str] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{path} 第 {line_no} 行不是合法 JSON：{exc}") from exc
        if not isinstance(row, dict):
            raise ValidationError(f"{path} 第 {line_no} 行必须是 JSON 对象")
        row["task"] = task
        row["data_task_name"] = data_task_name
        updated_lines.append(json.dumps(row, ensure_ascii=False))
    path.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")


def copy_and_relabel_dataset(
    source_root: Path | str,
    out_root: Path | str,
    *,
    task: str,
    data_task_name: str | None = None,
    repo_id: str | None = None,
    plan_only: bool = False,
) -> dict:
    """Create an aligned copy of a validated dataset with an updated language ``task``."""
    cleaned_task = str(task or "").strip()
    if not cleaned_task:
        raise ValidationError("--task 不能为空")

    src = Path(source_root).expanduser().resolve()
    dst = Path(out_root).expanduser().resolve()
    if not src.is_dir():
        raise ValidationError(f"源数据集根不存在：{src}")
    if dst.exists() or dst.is_symlink():
        raise ValidationError(f"输出目录已存在，拒绝覆盖：{dst}")
    if not dst.parent.is_dir():
        raise ValidationError(f"输出父目录不存在：{dst.parent}")
    if dst == src or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValidationError(f"输出目录不能与源目录重叠：{dst} vs {src}")

    report = validate_dataset(src)
    if not report.ok:
        raise ValidationError(f"源数据集未通过校验（{src}）：" + "；".join(report.issues))

    src_spec = _read_json(src / "meta" / "piper_collection.json")
    raw_short_name = data_task_name or src_spec.get("data_task_name") or src_spec.get("task") or ""
    resolved_data_task_name = resolve_data_task_name(cleaned_task, str(raw_short_name).strip() or None)
    if not DATA_TASK_NAME_RE.match(resolved_data_task_name):
        raise ValidationError(f"非法的 data_task_name：{resolved_data_task_name!r}")

    resolved_repo_id = repo_id or str(src_spec.get("repo_id") or f"local/{resolved_data_task_name}")

    if plan_only:
        return {
            "source": str(src),
            "output": str(dst),
            "repo_id": resolved_repo_id,
            "task": cleaned_task,
            "data_task_name": resolved_data_task_name,
            "total_episodes": report.episodes,
            "total_frames": report.frames,
        }

    from lerobot.datasets.dataset_tools import modify_tasks
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    partial = dst.parent / f".{dst.name}.partial-{os.getpid()}"
    if partial.exists() or partial.is_symlink():
        raise RuntimeFailure(f"临时目录已存在，请先清理：{partial}")

    try:
        shutil.copytree(src, partial)
        dataset = LeRobotDataset(repo_id=resolved_repo_id, root=partial)
        modify_tasks(dataset, new_task=cleaned_task)

        meta_dir = partial / "meta"
        _update_collection_spec(
            meta_dir,
            src_root=src,
            out_root=dst,
            task=cleaned_task,
            data_task_name=resolved_data_task_name,
            repo_id=resolved_repo_id,
        )
        _update_episode_annotations(
            meta_dir,
            task=cleaned_task,
            data_task_name=resolved_data_task_name,
        )

        out_report = validate_dataset(partial, expect_episodes=report.episodes)
        if not out_report.ok:
            raise RuntimeFailure("重标副本校验未通过：" + "；".join(out_report.issues))
        if out_report.frames != report.frames:
            raise RuntimeFailure(f"重标副本帧数不符：{out_report.frames} != {report.frames}")

        os.rename(partial, dst)
    finally:
        if partial.exists():
            shutil.rmtree(partial, ignore_errors=True)

    return {
        "source": str(src),
        "output": str(dst),
        "repo_id": resolved_repo_id,
        "task": cleaned_task,
        "data_task_name": resolved_data_task_name,
        "total_episodes": report.episodes,
        "total_frames": report.frames,
    }
