"""`piper-suite check` subcommand handlers."""

from __future__ import annotations

import argparse
import concurrent.futures
import importlib.metadata
import importlib.util
import json
import os
import shutil
import sys
import time
from pathlib import Path

from piper_suite.cli.common import add_machine_options, resolve_machine_config
from piper_suite.errors import EXIT_OK, EXIT_RUNTIME, EXIT_VALIDATION, RuntimeFailure

REQUIRED_SYSTEM_TOOLS: tuple[str, ...] = ("ip", "candump", "v4l2-ctl", "ffmpeg")


def _print_report(report) -> int:
    for item in report.items:
        tag = "[PASS]" if item.ok else "[FAIL]"
        stream = sys.stdout if item.ok else sys.stderr
        suffix = f"：{item.detail}" if item.detail else ""
        print(f"{tag} {item.name}{suffix}", file=stream)
    for line in report.info:
        print(f"[INFO] {line}")
    return EXIT_OK if report.passed else EXIT_RUNTIME


def _run_check_env(strict_tools: bool) -> int:
    results: list[tuple[str, bool, str]] = []

    py_ok = sys.version_info[:2] == (3, 11)
    results.append(("python==3.11", py_ok, sys.version.split()[0]))

    try:
        import lerobot

        lr_ver = getattr(lerobot, "__version__", "")
        results.append(("lerobot==0.4.4", lr_ver == "0.4.4", lr_ver))
    except Exception as exc:  # noqa: BLE001
        results.append(("lerobot==0.4.4", False, str(exc)))

    spec = importlib.util.find_spec("piper_suite")
    suite_ok = spec is not None and spec.origin is not None
    results.append(("piper_suite", suite_ok, str(spec.origin) if spec else "未安装"))

    try:
        import yaml

        results.append(("pyyaml", hasattr(yaml, "safe_load"), "available"))
    except Exception as exc:  # noqa: BLE001
        results.append(("pyyaml", False, str(exc)))

    try:
        sdk_ver = importlib.metadata.version("piper-sdk")
        results.append(("piper-sdk", bool(sdk_ver), sdk_ver))
    except Exception as exc:  # noqa: BLE001
        results.append(("piper-sdk", False, str(exc)))

    py_path = os.environ.get("PYTHONPATH", "")
    results.append(
        (
            "PYTHONPATH_clean",
            not py_path,
            "clean" if not py_path else f"非空（{py_path}），建议 source scripts/activate.sh",
        )
    )

    for tool in REQUIRED_SYSTEM_TOOLS:
        located = shutil.which(tool)
        if strict_tools:
            results.append((f"tool:{tool}", bool(located), located or f"未找到 {tool}"))
        else:
            tag = "PASS" if located else "WARN"
            print(f"[{tag}] tool:{tool}：{located or f'未找到 {tool}'}")

    passed = True
    for name, ok, detail in results:
        tag = "[PASS]" if ok else "[FAIL]"
        stream = sys.stdout if ok else sys.stderr
        print(f"{tag} {name}：{detail}", file=stream)
        if not ok:
            passed = False
    return EXIT_OK if passed else EXIT_RUNTIME


def _run_check_probe(args: argparse.Namespace) -> int:
    from piper_suite.data.collect import probe_snapshot
    from piper_suite.hardware.camera import OpenCVCamera
    from piper_suite.hardware.can import PiperConnection

    machine = resolve_machine_config(
        args.machine,
        can_override=args.can,
        ext_camera_override=args.external_camera,
        wri_camera_override=args.wrist_camera,
        width_override=args.width,
        height_override=args.height,
        camera_fps_override=args.camera_fps,
    )
    conn = PiperConnection(machine.can_interface)
    cameras: dict[str, OpenCVCamera] = {}
    last_report: dict | None = None
    valid_snapshots = 0
    try:
        cameras["external"] = OpenCVCamera.from_config(machine.external_camera)
        cameras["wrist"] = OpenCVCamera.from_config(machine.wrist_camera)
        conn.connect()
        deadline = time.monotonic() + args.duration
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            while time.monotonic() < deadline:
                futs = {name: pool.submit(cam.read) for name, cam in cameras.items()}
                arm = conn.read_frame()
                frames = {name: fut.result() for name, fut in futs.items()}
                last_report = probe_snapshot(arm, frames, time.time())
                valid_snapshots += int(last_report["valid"])
                time.sleep(1.0 / max(args.fps, 1))
    finally:
        for cam in cameras.values():
            cam.close()
        conn.disconnect()

    report = last_report or {"valid": False, "error": "probe duration produced no samples"}
    report["valid_snapshots"] = valid_snapshots
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return EXIT_OK if valid_snapshots > 0 else EXIT_VALIDATION


def register_check_parser(subparsers: argparse._SubParsersAction) -> None:
    check_parser = subparsers.add_parser("check", help="环境、配置、硬件与数据集全链路诊断")
    check_sub = check_parser.add_subparsers(dest="check_cmd", required=True, metavar="<target>")

    env_p = check_sub.add_parser("env", help="软件环境、依赖隔离与系统工具链检查")
    env_p.add_argument("--strict-tools", action="store_true", help="缺少 ip/candump/v4l2-ctl/ffmpeg 时判失败")

    cfg_p = check_sub.add_parser("config", help="校验 machine.toml 配置与设备节点")
    cfg_p.add_argument("--machine", default="configs/machine.toml", help="硬件配置文件路径")
    cfg_p.add_argument("--allow-missing", action="store_true", help="设备节点不存在时不报错")

    can_p = check_sub.add_parser("can", help="只读检查 CAN 链路状态与波特率")
    can_p.add_argument("--machine", default=None)
    can_p.add_argument("--can", default=None)

    cam_p = check_sub.add_parser("camera", help="单从臂纯相机独立取图、分辨率与 skew 检查")
    add_machine_options(cam_p)
    cam_p.add_argument("--samples", type=int, default=5)
    cam_p.add_argument("--max-skew", type=float, default=0.08)

    state_p = check_sub.add_parser("state", help="单从臂只读 CAN 状态自检")
    state_p.add_argument("--machine", default=None)
    state_p.add_argument("--can", default=None)
    state_p.add_argument("--wait", type=float, default=2.0)
    state_p.add_argument("--joints-only", action="store_true")

    probe_p = check_sub.add_parser("probe", help="主从只读 CAN + 双相机同步探针")
    add_machine_options(probe_p)
    probe_p.add_argument("--duration", type=float, default=5.0)
    probe_p.add_argument("--fps", type=int, default=10)

    ds_p = check_sub.add_parser("dataset", help="校验标准 3 路数据集完整性与标注")
    ds_p.add_argument("root", type=Path, help="数据集根目录")
    ds_p.add_argument("--expect-episodes", type=int, default=None)


def handle_check(args: argparse.Namespace) -> int:
    cmd = args.check_cmd
    if cmd == "env":
        return _run_check_env(args.strict_tools)
    if cmd == "config":
        from piper_suite.config.machine import load_machine_config

        cfg = load_machine_config(args.machine, check_devices=not args.allow_missing)
        print(
            f"[PASS] 配置有效：can={cfg.can_interface} "
            f"ext={cfg.external_camera.path}({cfg.external_camera.width}x{cfg.external_camera.height}@{cfg.external_camera.fps}) "
            f"wri={cfg.wrist_camera.path}({cfg.wrist_camera.width}x{cfg.wrist_camera.height}@{cfg.wrist_camera.fps})"
        )
        return EXIT_OK
    if cmd == "can":
        from piper_suite.hardware.check import check_can_link

        machine = resolve_machine_config(args.machine, can_override=args.can)
        return _print_report(check_can_link(machine.can_interface))
    if cmd == "camera":
        from piper_suite.hardware.check import check_cameras_only

        machine = resolve_machine_config(
            args.machine,
            can_override=args.can,
            ext_camera_override=args.external_camera,
            wri_camera_override=args.wrist_camera,
            width_override=args.width,
            height_override=args.height,
            camera_fps_override=args.camera_fps,
        )
        return _print_report(
            check_cameras_only(
                machine.external_camera,
                machine.wrist_camera,
                samples=args.samples,
                max_skew_s=args.max_skew,
            )
        )
    if cmd == "state":
        from piper_suite.hardware.can import PiperConnection
        from piper_suite.hardware.check import check_arm_state

        machine = resolve_machine_config(args.machine, can_override=args.can)
        with PiperConnection(machine.can_interface) as conn:
            if args.joints_only:
                frame = conn.wait_fresh(timeout_s=args.wait, min_hz=1.0)
                status = conn.read_status()
                degs = " ".join(f"{v / 1000.0:.3f}" for v in frame.state_joints)
                print(f"joints_deg: {degs}")
                print(f"gripper_mm: {frame.state_gripper / 1000.0:.3f}  mode: {status.gripper_mode}")
                return EXIT_OK
            return _print_report(check_arm_state(conn, wait_s=args.wait))
    if cmd == "probe":
        return _run_check_probe(args)
    if cmd == "dataset":
        from piper_suite.data.validate import validate_dataset

        report = validate_dataset(args.root, expect_episodes=args.expect_episodes)
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return EXIT_OK if report.ok else EXIT_VALIDATION
    raise RuntimeFailure(f"未知 check 子命令：{cmd}")
