"""Validate a recorded Piper dataset before training."""

import argparse
import json
from pathlib import Path

import numpy as np
import pyarrow.dataset as pa_dataset


REQUIRED_COLUMNS = {
    "observation.state",
    "action",
    "observation.state_raw",
    "action_raw",
    "observation.stream_age_s",
    "observation.camera_age_s",
    "observation.stream_hz",
    "observation.host_time_s",
}


def inspect_dataset(root: str | Path) -> dict:
    root = Path(root)
    parquet_files = sorted((root / "data").rglob("*.parquet"))
    issues = []
    if not parquet_files:
        return {"root": str(root), "episodes": 0, "frames": 0, "issues": ["no parquet data files"]}

    table = pa_dataset.dataset(parquet_files, format="parquet").to_table()
    columns = set(table.column_names)
    missing = sorted(REQUIRED_COLUMNS - columns)
    if missing:
        issues.append(f"missing columns: {missing}")

    episode_values = np.asarray(table["episode_index"].to_pylist())
    episode_count = int(np.unique(episode_values).size)
    frame_count = int(table.num_rows)
    metrics = {}

    for name in ("observation.state", "action"):
        if name in columns:
            values = np.asarray(table[name].to_pylist(), dtype=np.float64)
            metrics[f"{name}.nan_count"] = int(np.isnan(values).sum())
            if metrics[f"{name}.nan_count"]:
                issues.append(f"{name} contains NaN")

    if "observation.stream_age_s" in columns:
        stream_age = np.asarray(
            table["observation.stream_age_s"].to_pylist(), dtype=np.float64
        )
        state_age = stream_age[:, :2]
        action_age = stream_age[:, 2:]
        metrics["observation.state_stream_age_s.max"] = float(np.max(state_age))
        metrics["observation.action_hold_age_s.max"] = float(np.max(action_age))
        if np.max(state_age) > 0.2:
            issues.append("follower state stream age exceeds 0.2s")

    if "observation.camera_age_s" in columns:
        camera_age = np.asarray(
            table["observation.camera_age_s"].to_pylist(), dtype=np.float64
        )
        metrics["observation.camera_age_s.max"] = float(np.max(camera_age))
        if np.max(camera_age) > 0.2:
            issues.append("observation.camera_age_s exceeds 0.2s")

    if "observation.stream_hz" in columns:
        stream_hz = np.asarray(table["observation.stream_hz"].to_pylist(), dtype=np.float64)
        state_hz = stream_hz[:, :2]
        action_hz = stream_hz[:, 2:]
        metrics["observation.state_stream_hz.min"] = float(np.min(state_hz))
        metrics["observation.action_stream_hz.max"] = float(np.max(action_hz))
        if np.min(state_hz) <= 0:
            issues.append("one or more follower state streams have non-positive Hz")
        if np.max(action_hz) <= 0:
            issues.append("leader action streams were never observed")

    annotation_path = root / "meta" / "piper_episodes.jsonl"
    if annotation_path.exists():
        annotation_count = sum(1 for line in annotation_path.read_text(encoding="utf-8").splitlines() if line)
        metrics["annotation_count"] = annotation_count
        if annotation_count != episode_count:
            issues.append(f"annotation count {annotation_count} != episode count {episode_count}")

    return {
        "root": str(root),
        "episodes": episode_count,
        "frames": frame_count,
        "metrics": metrics,
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a Piper LeRobot dataset")
    parser.add_argument("root", type=Path)
    parser.add_argument("--expect-episodes", type=int)
    args = parser.parse_args(argv)
    report = inspect_dataset(args.root)
    if args.expect_episodes is not None and report["episodes"] != args.expect_episodes:
        report["issues"].append(
            f"expected {args.expect_episodes} episodes, found {report['episodes']}"
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not report["issues"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
