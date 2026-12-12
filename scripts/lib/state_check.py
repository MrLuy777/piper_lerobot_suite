"""从臂只读状态自检。

由 scripts/check/state.sh 调用；参数、退出码与失败处理见 docs/命令参考/check-state.md。
只读：ConnectPort(piper_init=False)，不发使能、不回零、不切模式、不改主从角色。
"""

from __future__ import annotations

import argparse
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

MIN_HZ = 150.0
MAX_AGE_S = 0.2
# 零位附近固件会报出 -0.2° / +0.3° 这类偏移（关节到位失败也是同一原因），
# 所以限位留 1° 容差；超过 1° 才算真的越界。
LIMIT_TOLERANCE_DEG = 1.0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="从臂只读状态自检")
    parser.add_argument("--can", default="can0")
    parser.add_argument("--wait", type=float, default=2.0)
    parser.add_argument("--joints-only", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)

    from piper_sdk import C_PiperInterface_V3

    arm = C_PiperInterface_V3(args.can)
    arm.ConnectPort(piper_init=False)
    try:
        deadline = time.monotonic() + max(args.wait, 0.0)
        joints = arm.GetArmJointMsgs()
        gripper = arm.GetArmGripperMsgs_V3()
        while time.monotonic() < deadline:
            joints = arm.GetArmJointMsgs()
            gripper = arm.GetArmGripperMsgs_V3()
            if float(joints.Hz) > 0 and float(joints.time_stamp) > 0:
                break
            time.sleep(0.05)
        time.sleep(0.1)
        joints = arm.GetArmJointMsgs()
        gripper = arm.GetArmGripperMsgs_V3()

        degrees = [
            float(getattr(joints.joint_state, f"joint_{index}")) / 1000.0
            for index in range(1, 7)
        ]
        gripper_um = float(gripper.gripper_state.grippers_val)
        gripper_mode = int(gripper.gripper_state.mode)

        if args.joints_only:
            print("joints_deg: " + " ".join(f"{value:.3f}" for value in degrees))
            print(f"gripper_mm: {gripper_um / 1000.0:.3f}  mode: {gripper_mode}")
            return 0

        status = arm.GetArmStatus().arm_status
        enabled = arm.GetArmEnableStatus()
        failures = 0

        def check(label: str, ok: bool, detail: str = "") -> None:
            nonlocal failures
            if ok:
                print(f"[PASS] {label}{detail}")
            else:
                print(f"[FAIL] {label}{detail}", file=sys.stderr)
                failures += 1

        joint_hz = float(joints.Hz)
        gripper_hz = float(gripper.Hz)
        age = time.time() - float(joints.time_stamp)
        check(f"关节流 {joint_hz:.0f} Hz", joint_hz >= MIN_HZ)
        check(f"夹爪流 {gripper_hz:.0f} Hz", gripper_hz >= MIN_HZ)
        check(f"时间戳 age {age:.3f} s", 0.0 <= age <= MAX_AGE_S)
        check(
            f"夹爪宽度模式（{gripper_mode}）",
            gripper_mode == 0,
            "" if gripper_mode == 0 else "：读数是角度不是宽度，µm 换算不成立",
        )
        outside = [
            f"j{index + 1}={value:.1f}°"
            for index, value in enumerate(degrees)
            if not JOINT_LIMITS_DEG[index][0] - LIMIT_TOLERANCE_DEG
            <= value
            <= JOINT_LIMITS_DEG[index][1] + LIMIT_TOLERANCE_DEG
        ]
        check("关节在机械限位内", not outside, "" if not outside else "：" + "，".join(outside))
        check(f"err_code {int(status.err_code)}", int(status.err_code) == 0)

        enabled_count = sum(1 for item in enabled if item)
        print(f"[INFO] 关节 {', '.join(f'{value:.1f}' for value in degrees)} °；夹爪 {gripper_um / 1000.0:.2f} mm")
        print(
            f"[INFO] 使能 {enabled_count}/{len(enabled)}；"
            f"ctrl_mode {status.ctrl_mode}；motion_status {status.motion_status}"
        )

        if failures:
            print(f"\n[错误] 从臂状态检查未通过：{failures} 项", file=sys.stderr)
            return 1
        print(f"\n[piper] 从臂状态健康（{args.can}）。")
        return 0
    finally:
        arm.DisconnectPort()


if __name__ == "__main__":
    sys.exit(main())
