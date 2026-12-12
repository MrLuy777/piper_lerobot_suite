"""姿态操作：读当前位姿、按数据集算目标、低速步进过去、失能与保持。

由 scripts/run/pose.sh 调用；参数、退出码与失败处理见 docs/命令参考/run-pose.md。
--show 只读；--goto / --release / --hold 会改臂的状态，必须显式指定并在终端确认。
"""

from __future__ import annotations

import argparse
import math
import sys
import time

# Piper 关节机械限位（度）
JOINT_LIMITS_DEG = (
    (-150.0, 150.0),
    (0.0, 180.0),
    (-170.0, 0.0),
    (-100.0, 100.0),
    (-70.0, 70.0),
    (-120.0, 120.0),
)
GRIPPER_LIMIT_MM = 68.0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Piper 姿态操作")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--show", action="store_true", help="只读：打印当前位姿与偏差")
    action.add_argument("--goto", action="store_true", help="低速步进到目标位姿")
    action.add_argument("--release", action="store_true", help="失能，臂变软（会塌）")
    action.add_argument("--hold", action="store_true", help="以当前位姿为目标重新使能")

    parser.add_argument("--can", default="can0")
    parser.add_argument("--target", default=None, help="7 个数：6 关节（度）+ 夹爪（mm）")
    parser.add_argument("--from-dataset", default=None, help="从数据集 episode 首帧算目标")
    parser.add_argument("--episodes", default=None, help="参与平均的 episode，逗号分隔；默认全部")
    parser.add_argument("--tol", type=float, default=15.0, help="--show 的容差（度）")
    parser.add_argument("--step-deg", type=float, default=1.0, help="每步步长（度）")
    parser.add_argument("--period-ms", type=int, default=100, help="每步间隔（毫秒）")
    parser.add_argument("--speed", type=int, default=10, help="固件速度百分比")
    parser.add_argument("--yes", action="store_true", help="跳过终端确认（脚本里用）")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不动臂")
    return parser.parse_args(argv)


# ── 读 / 写 ────────────────────────────────────────────────────────────────


def read_pose(arm):
    joints = arm.GetArmJointMsgs()
    gripper = arm.GetArmGripperMsgs_V3()
    degrees = [
        float(getattr(joints.joint_state, f"joint_{index}")) / 1000.0 for index in range(1, 7)
    ]
    return degrees, float(gripper.gripper_state.grippers_val) / 1000.0


def send_pose(arm, degrees, gripper_mm=None, speed: int = 10) -> None:
    """发一帧目标。gripper_mm 为 None 时不碰夹爪（0x159 一帧都不发）。"""
    arm.ModeCtrl(0x01, 0x01, int(speed), 0x00)
    arm.JointCtrl(*(round(value * 1000.0) for value in degrees))
    if gripper_mm is not None:
        arm.GripperCtrl(round(gripper_mm * 1000.0), 1000, 0x03, 0)


def wait_fresh(arm, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        joints = arm.GetArmJointMsgs()
        if float(joints.Hz) > 0 and float(joints.time_stamp) > 0:
            break
        time.sleep(0.05)
    time.sleep(0.1)


# ── 目标 ───────────────────────────────────────────────────────────────────


def parse_target(text: str):
    parts = [item.strip() for item in text.split(",") if item.strip()]
    if len(parts) != 7:
        raise ValueError(f"--target 需要 7 个数（6 关节 + 夹爪），收到 {len(parts)} 个")
    values = [float(item) for item in parts]
    return values[:6], values[6]


def target_from_dataset(root: str, episodes: str | None):
    import glob

    import numpy as np
    import pyarrow.parquet as pq

    paths = sorted(glob.glob(f"{root}/data/chunk-*/*.parquet"))
    if not paths:
        raise ValueError(f"不是 LeRobot 数据集（没有 data/chunk-*/*.parquet）：{root}")

    wanted = None
    if episodes:
        wanted = {int(item) for item in episodes.split(",") if item.strip()}

    rows = []
    for path in paths:
        table = pq.read_table(path, columns=["observation.state", "episode_index", "frame_index"])
        for state, episode, frame in zip(
            table.column("observation.state").to_pylist(),
            table.column("episode_index").to_pylist(),
            table.column("frame_index").to_pylist(),
            strict=True,
        ):
            if int(frame) != 0:
                continue
            if wanted is not None and int(episode) not in wanted:
                continue
            rows.append(state)
    if not rows:
        raise ValueError(f"数据集中没有 episode 首帧（episodes={episodes}）：{root}")

    mean = np.asarray(rows, dtype=np.float64).mean(axis=0)
    degrees = [math.degrees(float(value)) for value in mean[:6]]
    return degrees, float(mean[6]) * 1000.0


def check_limits(degrees, gripper_mm) -> list[str]:
    problems = []
    for index, value in enumerate(degrees):
        low, high = JOINT_LIMITS_DEG[index]
        if not low <= value <= high:
            problems.append(f"j{index + 1}={value:.1f}° 超出 [{low}, {high}]")
    if not 0.0 <= gripper_mm <= GRIPPER_LIMIT_MM:
        problems.append(f"夹爪 {gripper_mm:.1f} mm 超出 [0, {GRIPPER_LIMIT_MM}]")
    return problems


# ── 动作 ───────────────────────────────────────────────────────────────────


def format_pose(degrees, gripper_mm) -> str:
    joints = "  ".join(f"j{index + 1} {value:6.1f}" for index, value in enumerate(degrees))
    return f"{joints}  夹爪 {gripper_mm:5.1f} mm"


def resolve_target(args):
    if args.target is not None:
        return parse_target(args.target)
    if args.from_dataset is not None:
        return target_from_dataset(args.from_dataset, args.episodes)
    raise ValueError("需要 --target 或 --from-dataset")


def confirm(word: str, args) -> bool:
    if args.yes:
        return True
    try:
        answer = input(f"输入 {word} 继续，其它取消：")
    except EOFError:
        return False
    return answer.strip().upper() == word


def show(arm, args) -> int:
    wait_fresh(arm)
    degrees, gripper_mm = read_pose(arm)
    print(f"[当前] {format_pose(degrees, gripper_mm)}")
    if args.target is None and args.from_dataset is None:
        return 0

    target_deg, target_grip = resolve_target(args)
    print(f"[目标] {format_pose(target_deg, target_grip)}")
    deltas = [target - value for target, value in zip(target_deg, degrees, strict=True)]
    shown = "  ".join(f"{value:+6.1f}" for value in deltas)
    print(f"[偏差] {shown}  夹爪 {target_grip - gripper_mm:+5.1f} mm")
    worst = max(abs(value) for value in deltas)
    if worst > args.tol:
        print(f"[FAIL] 最大关节偏差 {worst:.1f}° > {args.tol:g}°，先摆位", file=sys.stderr)
        return 1
    print(f"[PASS] 最大关节偏差 {worst:.1f}° ≤ {args.tol:g}°")
    return 0


def goto(arm, args) -> int:
    target_deg, target_grip = resolve_target(args)
    problems = check_limits(target_deg, target_grip)
    if problems:
        print("[错误] 目标超出机械限位：" + "；".join(problems), file=sys.stderr)
        return 3

    wait_fresh(arm)
    start_deg, start_grip = read_pose(arm)
    deltas = [target - value for target, value in zip(target_deg, start_deg, strict=True)]
    steps = max(1, math.ceil(max(abs(value) for value in deltas) / args.step_deg))
    seconds = steps * args.period_ms / 1000.0

    print(f"[当前] {format_pose(start_deg, start_grip)}")
    print(f"[目标] {format_pose(target_deg, target_grip)}")
    print(f"[计划] 插值 {steps} 步 × {args.period_ms} ms ≈ {seconds:.1f} s，固件速度 {args.speed}%")
    if args.dry_run:
        print("[计划] --dry-run，不动臂")
        return 0
    if not confirm("GOTO", args):
        print("[取消] 未收到 GOTO")
        return 1

    send_pose(arm, start_deg, start_grip, min(args.speed, 10))
    time.sleep(0.2)
    if not all(arm.GetArmEnableStatus()):
        arm.EnablePiper()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not all(arm.GetArmEnableStatus()):
            time.sleep(0.1)

    timeout = time.monotonic() + seconds * 3 + 10.0
    last = start_deg
    last_move_t = time.monotonic()
    # 夹爪只在动之前设一次：0x159 每帧都带 enable+clear_err，跟着步进重复发会持续抽动
    if abs(target_grip - start_grip) > 0.5:
        send_pose(arm, start_deg, target_grip, min(args.speed, 10))
        time.sleep(0.5)
    try:
        for index in range(1, steps + 1):
            ratio = index / steps
            command = [
                value + delta * ratio for value, delta in zip(start_deg, deltas, strict=True)
            ]
            # 步进期间不碰夹爪：0x159 每帧都带 enable+clear_err，10 Hz 重复下发会让夹爪抽动
            send_pose(arm, command, None, args.speed)
            time.sleep(args.period_ms / 1000.0)

            actual_deg, _ = read_pose(arm)
            if max(abs(a - b) for a, b in zip(actual_deg, last, strict=True)) > 0.2:
                last, last_move_t = actual_deg, time.monotonic()
            elif time.monotonic() - last_move_t > 1.5:
                print("[错误] 关节 1.5 s 没有位移，可能卡住或目标不可达，已停发", file=sys.stderr)
                send_pose(arm, actual_deg, None, args.speed)
                return 1
            if time.monotonic() > timeout:
                print("[错误] 超过预计时长 3 倍仍未到位，已停发", file=sys.stderr)
                send_pose(arm, actual_deg, None, args.speed)
                return 1
    except KeyboardInterrupt:
        actual_deg, _ = read_pose(arm)
        send_pose(arm, actual_deg, None, args.speed)
        print("\n[中断] 停在当前位姿", file=sys.stderr)
        return 130

    send_pose(arm, target_deg, None, args.speed)
    time.sleep(0.3)
    actual_deg, actual_grip = read_pose(arm)
    print(f"[到达] {format_pose(actual_deg, actual_grip)}")
    worst = max(abs(a - b) for a, b in zip(actual_deg, target_deg, strict=True))
    if worst > 1.0:
        print(f"[FAIL] 与目标还差 {worst:.1f}°，检查限位或负载", file=sys.stderr)
        return 1
    print(f"[PASS] 与目标相差 {worst:.1f}°")
    return 0


def release(arm, args) -> int:
    wait_fresh(arm)
    degrees, gripper_mm = read_pose(arm)
    print(f"[当前] {format_pose(degrees, gripper_mm)}")
    print("[危险] 失能后臂会塌，先用手托住再继续。")
    if not confirm("RELEASE", args):
        print("[取消] 未收到 RELEASE")
        return 1
    arm.DisablePiper()
    time.sleep(0.5)
    enabled = arm.GetArmEnableStatus()
    if any(enabled):
        print(f"[FAIL] 仍有电机使能：{enabled}", file=sys.stderr)
        return 1
    print("[完成] 已失能，可以手扶摆位；摆好后跑 scripts/run/pose.sh --hold")
    return 0


def hold(arm, args) -> int:
    wait_fresh(arm)
    degrees, gripper_mm = read_pose(arm)
    print(f"[当前] {format_pose(degrees, gripper_mm)}")
    print("[计划] 以当前位姿为目标重新使能")
    if not confirm("HOLD", args):
        print("[取消] 未收到 HOLD")
        return 1
    send_pose(arm, degrees, gripper_mm, min(args.speed, 10))
    time.sleep(0.2)
    arm.EnablePiper()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not all(arm.GetArmEnableStatus()):
        time.sleep(0.1)
    enabled = arm.GetArmEnableStatus()
    if not all(enabled):
        print(f"[FAIL] 使能未全部成功：{enabled}", file=sys.stderr)
        return 1
    print("[完成] 已使能并保持在当前位姿")
    return 0


def main(argv=None) -> int:
    args = parse_args(argv)
    from piper_sdk import C_PiperInterface_V3

    arm = C_PiperInterface_V3(args.can)
    arm.ConnectPort(piper_init=False)
    try:
        if args.goto:
            return goto(arm, args)
        if args.release:
            return release(arm, args)
        if args.hold:
            return hold(arm, args)
        return show(arm, args)
    except ValueError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 3
    finally:
        arm.DisconnectPort()


if __name__ == "__main__":
    sys.exit(main())
