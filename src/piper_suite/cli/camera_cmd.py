"""`piper-suite camera` subcommands: fixed external camera reference and drift check."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from piper_suite.cli.common import resolve_machine_config
from piper_suite.errors import EXIT_OK, EXIT_RUNTIME, UsageError

DEFAULT_REF_DIR = Path("configs/camera_reference")


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--machine", default=None, help="本机硬件配置文件（默认 configs/machine.toml）")
    p.add_argument("--external-camera", default=None, help="覆盖外置相机设备节点")
    p.add_argument("--ref-dir", type=Path, default=DEFAULT_REF_DIR, help="基准目录")


def register_camera_parser(subparsers: argparse._SubParsersAction) -> None:
    cam_p = subparsers.add_parser("camera", help="固定外部相机基准登记与偏移检测（ArUco）")
    sub = cam_p.add_subparsers(dest="camera_cmd", required=True, metavar="<target>")

    reg = sub.add_parser("register-ref", help="登记基准：ID 0-3 须在每一帧都被检测到")
    _add_common(reg)
    reg.add_argument("--frames", type=int, default=30)
    reg.add_argument("--force", action="store_true", help="覆盖已有基准")

    chk = sub.add_parser("check-ref", help="偏移检测：当前画面与基准对比")
    _add_common(chk)
    chk.add_argument("--frames", type=int, default=10)
    chk.add_argument("--warn-px", type=float, default=2.0)
    chk.add_argument("--fail-px", type=float, default=10.0)
    chk.add_argument("--warn-deg", type=float, default=0.3)
    chk.add_argument("--fail-deg", type=float, default=1.0)
    chk.add_argument("--preview", action="store_true", help="实时叠加预览（绿=基准，红=当前，q 退出）")


def _open_camera(args: argparse.Namespace):
    from piper_suite.hardware.camera import OpenCVCamera

    machine = resolve_machine_config(args.machine, ext_camera_override=args.external_camera)
    cfg = machine.external_camera
    return cfg, OpenCVCamera.from_config(cfg)


def _register(args: argparse.Namespace) -> int:
    from piper_suite.hardware import camera_ref as ref

    if args.frames < 1:
        raise UsageError("--frames 必须 >= 1")
    cfg, cam = _open_camera(args)
    try:
        images = ref.grab_frames(lambda: cam.read().image, args.frames)
    finally:
        cam.close()
    result = ref.aggregate_reference(images)
    for i in ref.REQUIRED_IDS:
        n = result.occurrences[i]
        print(f"ID {i}: {n}/{result.frames} ({100 * n / result.frames:.0f}%)")
    path = ref.save_reference(args.ref_dir, result, images[-1], device_path=cfg.path, force=args.force)
    print(f"[PASS] 基准已登记：{path}")
    return EXIT_OK


def _check(args: argparse.Namespace) -> int:
    from piper_suite.hardware import camera_ref as ref

    reference = ref.load_reference(args.ref_dir)
    thresholds = {
        "warn_px": args.warn_px,
        "fail_px": args.fail_px,
        "warn_deg": args.warn_deg,
        "fail_deg": args.fail_deg,
    }
    _cfg, cam = _open_camera(args)
    try:
        if args.preview:
            return _preview(cam, reference, thresholds)
        images = ref.grab_frames(lambda: cam.read().image, args.frames)
    finally:
        cam.close()
    report = ref.check_drift(reference, images, **thresholds)
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return EXIT_RUNTIME if report.status == ref.STATUS_FAIL else EXIT_OK


def _preview(cam, reference, thresholds: dict) -> int:
    import cv2

    from piper_suite.hardware import camera_ref as ref

    title = "Piper external camera drift (green=reference, red=current, q=quit)"
    detector = ref._detector()
    last = ref.STATUS_OK
    try:
        while True:
            rgb = cam.read().image
            current = ref.detect_markers(rgb, detector)
            report = ref.compare_corners(reference, current, **thresholds)
            last = report.status
            cv2.imshow(title, ref.draw_overlay(rgb, reference, report, current))
            if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                break
    finally:
        cv2.destroyAllWindows()
    return EXIT_RUNTIME if last == ref.STATUS_FAIL else EXIT_OK


def handle_camera(args: argparse.Namespace) -> int:
    if args.camera_cmd == "register-ref":
        return _register(args)
    if args.camera_cmd == "check-ref":
        return _check(args)
    raise UsageError(f"未知 camera 子命令：{args.camera_cmd}")
