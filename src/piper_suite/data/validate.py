"""Strict dataset integrity validator for standard 3-way Piper LeRobot datasets."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow.dataset as pa_dataset

from piper_suite.specs import ACTION_KEY, IMAGE_KEYS, STATE_KEY


@dataclass
class DatasetValidationReport:
    """Structured dataset validation result."""

    root: Path
    episodes: int
    frames: int
    metrics: dict[str, object] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def to_dict(self) -> dict[str, object]:
        return {
            "root": str(self.root),
            "episodes": self.episodes,
            "frames": self.frames,
            "metrics": self.metrics,
            "issues": list(self.issues),
        }


def validate_dataset(
    root: Path | str,
    *,
    expect_episodes: int | None = None,
    require_annotations: bool = True,
    require_collection_spec: bool = True,
) -> DatasetValidationReport:
    """Validate parquet data, standard 3-way schema, meta/info.json, and mandatory annotations."""
    root_path = Path(root)
    issues: list[str] = []
    metrics: dict[str, object] = {}

    info_path = root_path / "meta" / "info.json"
    info: dict | None = None
    if not info_path.is_file():
        issues.append(f"missing meta/info.json: {info_path}")
    else:
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            issues.append(f"invalid meta/info.json: {exc}")

    parquet_files = sorted((root_path / "data").rglob("*.parquet"))
    if not parquet_files:
        issues.append("no parquet data files")
        return DatasetValidationReport(
            root=root_path,
            episodes=0,
            frames=0,
            metrics=metrics,
            issues=issues,
        )

    table = pa_dataset.dataset(parquet_files, format="parquet").to_table()
    columns = set(table.column_names)
    required_cols = {STATE_KEY, ACTION_KEY, "episode_index", "frame_index"}
    missing_cols = sorted(required_cols - columns)
    if missing_cols:
        issues.append(f"missing columns: {missing_cols}")

    episode_values = np.asarray(table["episode_index"].to_pylist(), dtype=np.int64)
    unique_episodes = sorted(int(ep) for ep in np.unique(episode_values))
    episode_count = len(unique_episodes)
    frame_count = int(table.num_rows)

    if unique_episodes != list(range(episode_count)):
        issues.append(f"episode_index is not contiguous 0..{episode_count - 1}: {unique_episodes}")

    for name in (STATE_KEY, ACTION_KEY):
        if name in columns:
            values = np.asarray(table[name].to_pylist(), dtype=np.float64)
            nan_count = int(np.isnan(values).sum())
            metrics[f"{name}.nan_count"] = nan_count
            if nan_count:
                issues.append(f"{name} contains {nan_count} NaN values")
            if values.ndim != 2 or values.shape[1] != 7:
                issues.append(f"{name} shape expected (N, 7), got {values.shape}")

    if info is not None:
        if int(info.get("total_episodes", -1)) != episode_count:
            issues.append(
                f"meta/info.json total_episodes={info.get('total_episodes')} != {episode_count}"
            )
        if int(info.get("total_frames", -1)) != frame_count:
            issues.append(
                f"meta/info.json total_frames={info.get('total_frames')} != {frame_count}"
            )
        features = info.get("features") or {}
        for img_key in IMAGE_KEYS:
            if img_key not in features:
                issues.append(f"meta/info.json missing image feature: {img_key}")
            elif features[img_key].get("dtype") == "video":
                videos = sorted((root_path / "videos" / img_key).rglob("*.mp4"))
                if not videos:
                    issues.append(f"missing video files for {img_key}")

    if expect_episodes is not None and episode_count != expect_episodes:
        issues.append(f"expected {expect_episodes} episodes, found {episode_count}")

    # P3-2 fix: missing meta/piper_episodes.jsonl must fail when require_annotations=True.
    annotations_path = root_path / "meta" / "piper_episodes.jsonl"
    if not annotations_path.is_file():
        if require_annotations:
            issues.append(f"missing mandatory annotations: {annotations_path}")
    else:
        rows: list[dict] = []
        for idx, line in enumerate(annotations_path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                issues.append(f"piper_episodes.jsonl line {idx} invalid JSON: {exc}")
                continue
            if not isinstance(row, dict):
                issues.append(f"piper_episodes.jsonl line {idx} must be a JSON object")
                continue
            rows.append(row)

        metrics["annotation_count"] = len(rows)
        if len(rows) != episode_count:
            issues.append(f"annotation count {len(rows)} != episode count {episode_count}")
        ann_indexes = [row.get("episode_index") for row in rows]
        if sorted(ann_indexes) != list(range(episode_count)):
            issues.append("piper_episodes.jsonl episode_index mismatch with dataset episodes")
        for row in rows:
            for key in ("task", "layout_id", "goal_region"):
                if not isinstance(row.get(key), str) or not row[key].strip():
                    issues.append(
                        f"piper_episodes.jsonl episode {row.get('episode_index')} missing {key}"
                    )

    if require_collection_spec:
        spec_path = root_path / "meta" / "piper_collection.json"
        if not spec_path.is_file():
            issues.append(f"missing {spec_path}")
        else:
            try:
                spec = json.loads(spec_path.read_text(encoding="utf-8"))
                for key in ("task", "layout_id"):
                    if not isinstance(spec.get(key), str) or not spec[key].strip():
                        issues.append(f"piper_collection.json missing {key}")
            except json.JSONDecodeError as exc:
                issues.append(f"invalid piper_collection.json: {exc}")

    quality_path = root_path / "meta" / "piper_quality.json"
    if quality_path.is_file():
        try:
            quality = json.loads(quality_path.read_text(encoding="utf-8"))
            metrics["quality"] = {
                k: quality.get(k)
                for k in ("max_state_age_s", "max_camera_age_s", "max_camera_skew_s", "min_state_hz", "max_action_hz")
            }
            if float(quality.get("max_state_age_s", 0.0)) > 0.2:
                issues.append(f"quality max_state_age_s={quality.get('max_state_age_s')} > 0.2")
            if float(quality.get("min_state_hz", 1.0)) <= 0:
                issues.append("quality min_state_hz <= 0")
            if float(quality.get("max_action_hz", 1.0)) <= 0:
                issues.append("quality max_action_hz <= 0")
        except json.JSONDecodeError as exc:
            issues.append(f"invalid piper_quality.json: {exc}")

    return DatasetValidationReport(
        root=root_path,
        episodes=episode_count,
        frames=frame_count,
        metrics=metrics,
        issues=issues,
    )
