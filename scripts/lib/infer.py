"""实机推理：影子（只记录、不下发）与闭环（--execute 才写控制帧）。

由 scripts/run/infer.sh 调用；参数、退出码与失败处理见 docs/命令参考/run-infer.md。

口径对齐 ACT 原仓 `imitate_episodes.py` 的 `eval_bc()`：每 `n_action_steps` 步重规划一次、
整块开环执行，默认 `n_action_steps = chunk_size`；一集固定时长、固定起点，结束后人工判成功。

安全的增量（ACT 原仓没有）：动作先裁到「训练包络 ∩ 机械限位」，再按上一条实际下发做单步
限幅；先发当前位姿再使能；state 超时 100 ms 停发；连续限幅超限停机；Ctrl-C 停发并保持。

退出码：0 成功；1 运行期失败；2 用法错误；3 契约/包络/数据集不合法；130 Ctrl-C。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from piper_collect.core import CameraFrame, RawArmFrame, raw_arm_to_si

OBS_KEYS = (
    "observation.state",
    "observation.state_raw",
    "observation.stream_age_s",
    "observation.camera_age_s",
    "observation.stream_hz",
    "observation.host_time_s",
    "observation.images.external",
    "observation.images.wrist",
)
IMAGE_KEYS = ("observation.images.external", "observation.images.wrist")
IMAGE_SHAPE = (3, 480, 640)

JOINT_STEP_RAD = 0.05
GRIPPER_STEP_M = 0.01
STATE_TIMEOUT_S = 0.1
CAMERA_TIMEOUT_S = 0.2
MAX_CLIP_STREAK = 10
ENVELOPE_MARGIN_RAD = 0.05
ENVELOPE_MARGIN_M = 0.005
GRIPPER_INDEX = 6
POSE_WARN_DEG = 15.0
ARM_NAMES = ("j1", "j2", "j3", "j4", "j5", "j6", "夹爪")


STOP_HINTS = {
    "stale": "先跑 scripts/check/state.sh / can.sh 看 CAN 是否在收帧",
    "camera_stale": "查相机节点与帧率（configs/cameras.toml + v4l2-ctl）",
    "clip_streak": "回影子看 action 与 cmd 差在哪一维，确认包络与观测对接",
    "predict_timeout": "单次推理超 1 s：换 GPU 或降 --fps",
}


class ConfigError(RuntimeError):
    """契约、包络或数据集不合法，对应退出码 3。"""


# ── 协议与参数 ────────────────────────────────────────────────────────────


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Piper 实机推理（影子 / 闭环）")
    parser.add_argument("--checkpoint", required=True, help=".../checkpoints/<step>/pretrained_model")
    parser.add_argument("--dataset", default=None, help="包络来源数据集根；默认从 checkpoint 推")
    parser.add_argument("--can", default="can0")
    parser.add_argument("--execute", action="store_true", help="闭环下发；不加为影子")
    parser.add_argument("--fps", type=float, default=30.0, help="控制频率，默认 30（数据集 fps）")
    parser.add_argument("--seconds", type=float, default=20.0, help="每集时长，默认 20；0 = 不限")
    parser.add_argument("--episodes", type=int, default=1, help="集数，默认 1")
    parser.add_argument(
        "--n-action-steps", type=int, default=None, help="每多少步重规划一次；默认 = chunk_size"
    )
    parser.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda"))
    parser.add_argument(
        "--action-stream",
        default="overlap",
        choices=("overlap", "idle"),
        help="影子期动作流的填法：overlap=与状态流重合，idle=冻结首帧",
    )
    parser.add_argument("--seed", type=int, default=1000)
    parser.add_argument("--label", default=None, choices=("success", "fail"), help="本集结果；不给就问")
    parser.add_argument("--no-label", action="store_true", help="不判本集结果")
    parser.add_argument("--record", action="store_true", help="每集存 external|wrist 拼接 mp4")
    parser.add_argument("--plan", action="store_true", help="只校验契约与包络，不碰硬件")
    parser.add_argument("--yes", action="store_true", help="跳过 ROLLOUT 确认")

    parser.add_argument("--external-camera", default=None)
    parser.add_argument("--wrist-camera", default=None)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--camera-fps", type=int, default=30)
    parser.add_argument("--captures-dir", default=None, help="运行目录的父目录，默认 captures/")
    parser.add_argument("--run-dir", default=None, help="显式指定运行目录")

    parser.add_argument(
        "--speed-mode",
        default="auto",
        choices=("auto", "fixed"),
        help="auto：每拍按本拍位移算速度，让固件用满一个控制周期；fixed：固定 --speed",
    )
    parser.add_argument(
        "--speed", type=int, default=50, help="fixed 模式的目标速度；auto 模式下作为上限，默认 50"
    )
    parser.add_argument("--speed-min", type=int, default=3, help="auto 模式的速度下限，默认 3")
    parser.add_argument(
        "--speed-gain", type=float, default=1.0, help="auto 模式的速度余量系数，默认 1.0"
    )
    parser.add_argument(
        "--max-joint-spd",
        type=float,
        default=3.0,
        help="固件 100%% 速度对应的关节上限 rad/s，默认 3.0（换算见 run-pose 文档）",
    )
    parser.add_argument("--state-timeout", type=float, default=STATE_TIMEOUT_S)
    parser.add_argument(
        "--wait-fresh", type=float, default=2.0, help="开跑前等第一帧新鲜 state 的时限 s"
    )
    parser.add_argument("--camera-timeout", type=float, default=CAMERA_TIMEOUT_S)
    parser.add_argument("--joint-step", type=float, default=JOINT_STEP_RAD)
    parser.add_argument("--gripper-step", type=float, default=GRIPPER_STEP_M)
    parser.add_argument("--max-clip-streak", type=int, default=MAX_CLIP_STREAK)
    parser.add_argument("--predict-limit-ms", type=float, default=1000.0)
    parser.add_argument("--gripper-effort", type=int, default=1000, help="0.001 N·m，默认 1000")
    parser.add_argument("--gripper-interval", type=float, default=0.3, help="两次夹爪目标的最小间隔 s")
    parser.add_argument("--gripper-deadband", type=float, default=0.0005, help="夹爪目标死区 m")
    parser.add_argument("--no-gripper", action="store_true", help="闭环时全程不动夹爪")

    args = parser.parse_args(argv)
    if args.fps <= 0:
        parser.error("--fps 必须大于 0")
    if args.seconds < 0:
        parser.error("--seconds 不能为负")
    if args.episodes < 1:
        parser.error("--episodes 必须是正整数")
    if args.n_action_steps is not None and args.n_action_steps < 1:
        parser.error("--n-action-steps 必须是正整数")
    if args.joint_step <= 0 or args.gripper_step <= 0:
        parser.error("--joint-step / --gripper-step 必须大于 0")
    if args.state_timeout <= 0 or args.camera_timeout <= 0:
        parser.error("--state-timeout / --camera-timeout 必须大于 0")
    if args.max_clip_streak < 0:
        parser.error("--max-clip-streak 不能为负")
    if not 0 <= args.speed_min <= 100:
        parser.error("--speed-min 必须在 0–100 之间")
    if not 0 < args.speed <= 100:
        parser.error("--speed 必须在 1–100 之间")
    if args.max_joint_spd <= 0:
        parser.error("--max-joint-spd 必须大于 0")
    if args.speed_gain <= 0:
        parser.error("--speed-gain 必须大于 0")
    if not args.plan:
        for name in ("external_camera", "wrist_camera"):
            if not getattr(args, name):
                parser.error("--external-camera / --wrist-camera 必填（影子与闭环都要取图）")
    return args


# ── 包络、限位与限幅（纯逻辑）─────────────────────────────────────────────


def envelope_from_stats(
    stats: dict,
    margin_rad: float = ENVELOPE_MARGIN_RAD,
    margin_m: float = ENVELOPE_MARGIN_M,
) -> list[tuple[float, float]]:
    """动作包络 = stats.json 里 action 的 min/max 各留余量。"""
    action = stats.get("action") or {}
    lows, highs = action.get("min"), action.get("max")
    if not isinstance(lows, list) or not isinstance(highs, list):
        raise ConfigError("stats.json 缺 action.min / action.max")
    if len(lows) != 7 or len(highs) != 7:
        raise ConfigError(f"action 统计不是 7 维：min={len(lows)} max={len(highs)}")
    limits = []
    for index, (low, high) in enumerate(zip(lows, highs, strict=True)):
        margin = margin_m if index == GRIPPER_INDEX else margin_rad
        limits.append((float(low) - margin, float(high) + margin))
    return limits


def mechanical_limits() -> list[tuple[float, float]]:
    """机械限位（rad / m）；度数口径只写在 pose.py。"""
    import pose

    limits = [(math.radians(low), math.radians(high)) for low, high in pose.JOINT_LIMITS_DEG]
    limits.append((0.0, pose.GRIPPER_LIMIT_MM / 1000.0))
    return limits


def intersect_limits(
    envelope: list[tuple[float, float]], mechanical: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    limits = []
    for index, ((env_lo, env_hi), (mech_lo, mech_hi)) in enumerate(
        zip(envelope, mechanical, strict=True)
    ):
        low, high = max(env_lo, mech_lo), min(env_hi, mech_hi)
        if low > high:
            name = ARM_NAMES[index]
            raise ConfigError(
                f"{name} 的包络与机械限位不相交：包络 [{env_lo:.3f}, {env_hi:.3f}]，"
                f"机械 [{mech_lo:.3f}, {mech_hi:.3f}]"
            )
        limits.append((low, high))
    return limits


def clamp_limits(values, limits) -> tuple[list[float], int]:
    """裁到包络 ∩ 机械限位；返回 (裁剪后的值, 被裁的维数)。"""
    clamped = []
    hits = 0
    for value, (low, high) in zip(values, limits, strict=True):
        number = float(value)
        if number < low:
            clamped.append(low)
            hits += 1
        elif number > high:
            clamped.append(high)
            hits += 1
        else:
            clamped.append(number)
    return clamped, hits


def limit_step(
    target,
    base,
    joint_step: float = JOINT_STEP_RAD,
    gripper_step: float = GRIPPER_STEP_M,
) -> tuple[list[float], int]:
    """单步限幅：相对上一条实际下发的目标，关节 ≤joint_step、夹爪 ≤gripper_step。"""
    limited = []
    hits = 0
    for index, (value, previous) in enumerate(zip(target, base, strict=True)):
        cap = gripper_step if index == GRIPPER_INDEX else joint_step
        delta = float(value) - float(previous)
        if delta > cap:
            limited.append(float(previous) + cap)
            hits += 1
        elif delta < -cap:
            limited.append(float(previous) - cap)
            hits += 1
        else:
            limited.append(float(value))
    return limited, hits


def action_statistics(rows, band: dict | None = None) -> dict:
    """逐维统计动作；给了 band（数据集 action 的 q01/q99）就额外数越界步数。"""
    array = np.asarray(rows, dtype=np.float64)
    if array.ndim != 2 or array.shape[1] != 7:
        raise RuntimeError(f"动作统计需要 (steps, 7)，收到 {array.shape}")
    result = {
        "steps": int(array.shape[0]),
        "min": [round(float(value), 4) for value in array.min(axis=0)],
        "max": [round(float(value), 4) for value in array.max(axis=0)],
        "mean": [round(float(value), 4) for value in array.mean(axis=0)],
        "std": [round(float(value), 4) for value in array.std(axis=0)],
        "outside_q01_q99": None,
    }
    if band is not None:
        low = np.asarray(band["q01"], dtype=np.float64)
        high = np.asarray(band["q99"], dtype=np.float64)
        outside = ((array < low) | (array > high)).sum(axis=0)
        result["outside_q01_q99"] = [int(value) for value in outside]
    return result


def adaptive_speed(
    step_rad: float,
    period: float,
    max_joint_spd: float = 3.0,
    gain: float = 1.0,
    low: int = 3,
    high: int = 100,
) -> int:
    """让固件正好用满一个控制周期走完这一拍。

    固件对每个目标都做「加速 → 到位 → 停」：速度给大了，几十毫秒就走完、剩下时间站着等
    下一帧，整段运动就是控制频率的冲停（GOTO 的顿挫是同一机制，见 7468869）；速度给小了
    又追不上。每拍按 step/(上限速度 × 周期) 折算百分比，夹在 [low, high]。
    """
    if period <= 0 or max_joint_spd <= 0:
        return int(high)
    percent = float(step_rad) / (max_joint_spd * period) * 100.0 * gain
    return int(min(max(round(percent), int(low)), int(high)))


# ── 动作流的三组填法 ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class ActionStream:
    joints: list[float]
    gripper: float
    joint_timestamp: float
    gripper_timestamp: float
    joint_hz: float
    gripper_hz: float


def overlap_stream(arm: RawArmFrame) -> ActionStream:
    """影子组 A：没有主臂，按「主臂与从臂重合」用状态流当动作流（age≈0、Hz 取状态流）。"""
    return ActionStream(
        joints=list(arm.state_joints),
        gripper=float(arm.state_gripper),
        joint_timestamp=float(arm.state_joint_timestamp),
        gripper_timestamp=float(arm.state_gripper_timestamp),
        joint_hz=float(arm.state_joint_hz),
        gripper_hz=float(arm.state_gripper_hz),
    )


def idle_stream(frozen: ActionStream, start: float) -> ActionStream:
    """影子组 B：按「主臂全程静止」——动作值冻结在首帧，age 从 0 累积，Hz=0。"""
    return ActionStream(
        joints=list(frozen.joints),
        gripper=frozen.gripper,
        joint_timestamp=float(start),
        gripper_timestamp=float(start),
        joint_hz=0.0,
        gripper_hz=0.0,
    )


def command_stream(command, sent_at: float, hz: float) -> ActionStream:
    """闭环：动作流就是自己上一条下发的指令。"""
    return ActionStream(
        joints=[float(value) for value in command[:6]],
        gripper=float(command[GRIPPER_INDEX]),
        joint_timestamp=float(sent_at),
        gripper_timestamp=float(sent_at),
        joint_hz=float(hz),
        gripper_hz=float(hz),
    )


# ── 8 路观测 ──────────────────────────────────────────────────────────────


def build_observation(
    arm: RawArmFrame,
    cameras: dict[str, CameraFrame],
    stream: ActionStream,
    now_unix: float,
    episode_elapsed: float,
) -> tuple[dict, float, float]:
    """构造 checkpoint 要的 8 路观测；返回 (观测, state 最大 age, 相机最大 age)。"""
    missing = [name for name in ("external", "wrist") if name not in cameras]
    if missing:
        raise RuntimeError(f"缺相机帧：{missing}")

    state_raw = np.asarray([*arm.state_joints, arm.state_gripper], dtype=np.float32)
    stream_age = np.asarray(
        [
            now_unix - float(arm.state_joint_timestamp),
            now_unix - float(arm.state_gripper_timestamp),
            now_unix - stream.joint_timestamp,
            now_unix - stream.gripper_timestamp,
        ],
        dtype=np.float32,
    )
    camera_age = np.asarray(
        [now_unix - cameras["external"].timestamp, now_unix - cameras["wrist"].timestamp],
        dtype=np.float32,
    )
    stream_hz = np.asarray(
        [
            float(arm.state_joint_hz),
            float(arm.state_gripper_hz),
            stream.joint_hz,
            stream.gripper_hz,
        ],
        dtype=np.float32,
    )
    observation = {
        "observation.state": raw_arm_to_si(arm.state_joints, arm.state_gripper),
        "observation.state_raw": state_raw,
        "observation.stream_age_s": stream_age,
        "observation.camera_age_s": camera_age,
        "observation.stream_hz": stream_hz,
        "observation.host_time_s": np.asarray(
            [float(now_unix), float(episode_elapsed)], dtype=np.float64
        ),
        "observation.images.external": cameras["external"].image,
        "observation.images.wrist": cameras["wrist"].image,
    }
    state_age = float(max(stream_age[0], stream_age[1]))
    camera_max_age = float(max(camera_age[0], camera_age[1]))
    return observation, state_age, camera_max_age


def check_contract(checkpoint: Path) -> list[str]:
    """核对 checkpoint 的 input_features 与本脚本构造的 8 路是否一致。"""
    config_path = Path(checkpoint) / "config.json"
    if not config_path.is_file():
        return [f"不是 checkpoint（缺 config.json）：{checkpoint}"]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    features = config.get("input_features") or {}
    problems = []
    unbuilt = sorted(set(features) - set(OBS_KEYS))
    unused = sorted(set(OBS_KEYS) - set(features))
    if unbuilt:
        problems.append(f"checkpoint 要的输入本脚本没有构造：{', '.join(unbuilt)}")
    if unused:
        problems.append(f"本脚本构造了 checkpoint 不要的输入：{', '.join(unused)}")
    for key in IMAGE_KEYS:
        shape = tuple((features.get(key) or {}).get("shape") or ())
        if shape != IMAGE_SHAPE:
            problems.append(f"{key} 的形状是 {shape}，本仓按 {IMAGE_SHAPE}")
    return problems


def resolve_dataset_root(checkpoint: Path, override: str | None) -> Path:
    if override:
        root = Path(override).expanduser()
    else:
        train_config = Path(checkpoint) / "train_config.json"
        if not train_config.is_file():
            raise ConfigError(
                f"缺 train_config.json，推不出包络数据集：{train_config}；用 --dataset 指定"
            )
        config = json.loads(train_config.read_text(encoding="utf-8"))
        raw_root = (config.get("dataset") or {}).get("root") or ""
        if not raw_root:
            raise ConfigError("train_config.json 里没有 dataset.root；用 --dataset 指定")
        root = Path(raw_root).expanduser()
    root = root.resolve()
    if not (root / "meta" / "stats.json").is_file():
        raise ConfigError(f"不是 LeRobot 数据集根（缺 meta/stats.json）：{root}")
    return root


def resolve_limits(
    checkpoint: Path, override: str | None
) -> tuple[list[tuple[float, float]], Path, dict]:
    root = resolve_dataset_root(checkpoint, override)
    stats = json.loads((root / "meta" / "stats.json").read_text(encoding="utf-8"))
    envelope = envelope_from_stats(stats)
    return intersect_limits(envelope, mechanical_limits()), root, stats


def format_limits(limits) -> str:
    lines = []
    for name, (low, high) in zip(ARM_NAMES, limits, strict=True):
        unit = "m" if name == "夹爪" else "rad"
        lines.append(f"    {name:3s} {low:7.3f} – {high:7.3f} {unit}")
    return "\n".join(lines)


# ── 相机：后台抓帧，主循环只取最新帧 ──────────────────────────────────────


class CameraGrabber:
    """按相机帧率在后台持续取图，避免取图阻塞控制周期。"""

    def __init__(self, name: str, camera, fps: float):
        self.name = name
        self.camera = camera
        self.period = 1.0 / max(float(fps), 1.0)
        self.frames = 0
        self._lock = threading.Lock()
        self._frame: CameraFrame | None = None
        self._error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name=f"camera-{self.name}", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        next_tick = time.monotonic()
        while not self._stop.is_set():
            try:
                frame = self.camera.read()
            except Exception as exception:  # noqa: BLE001 - 相机掉线必须留下错误而不是让线程静默退掉
                with self._lock:
                    self._error = str(exception)
                return
            with self._lock:
                self._frame = frame
                self.frames += 1
            next_tick += self.period
            delay = next_tick - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
            else:
                next_tick = time.monotonic()

    def latest(self, timeout: float = 1.0) -> CameraFrame:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self._error is not None:
                    raise RuntimeError(f"相机 {self.name} 读取失败：{self._error}")
                if self._frame is not None:
                    return self._frame
            time.sleep(0.01)
        raise RuntimeError(f"相机 {self.name} {timeout:g} s 内没有新帧")

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def open_cameras(args) -> dict:
    from piper_collect.camera import OpenCVCamera

    cameras = {}
    try:
        cameras["external"] = OpenCVCamera(
            args.external_camera, args.width, args.height, args.camera_fps
        )
        cameras["wrist"] = OpenCVCamera(
            args.wrist_camera, args.width, args.height, args.camera_fps
        )
    except Exception:
        for camera in cameras.values():
            camera.close()
        raise
    return cameras


# ── 策略与设备 ────────────────────────────────────────────────────────────


def resolve_device(name: str):
    import torch

    if name == "auto":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device(name)


def load_policy(checkpoint: Path, args):
    from lerobot.policies.act.modeling_act import ACTPolicy
    from lerobot.policies.factory import make_pre_post_processors

    device = resolve_device(args.device)
    policy = ACTPolicy.from_pretrained(str(checkpoint))
    policy = policy.to(device)
    policy.config.device = device.type

    chunk = int(policy.config.chunk_size)
    steps = chunk if args.n_action_steps is None else int(args.n_action_steps)
    if steps > chunk:
        print(f"[警告] --n-action-steps {steps} 超过 chunk_size {chunk}，按 {chunk} 用")
        steps = chunk
    policy.config.n_action_steps = steps
    # 队列的 maxlen 在 reset() 里按 n_action_steps 定，改完必须重建，否则仍按旧长度消费
    policy.reset()

    overrides = {"device_processor": {"device": device.type}}
    pre, post = make_pre_post_processors(
        policy.config,
        pretrained_path=str(checkpoint),
        preprocessor_overrides=overrides,
        postprocessor_overrides=overrides,
    )
    return policy, pre, post, device


def predict(policy, pre, post, device, observation) -> tuple[np.ndarray, float, bool]:
    """跑一步推理；返回 (动作, 本步耗时 ms, 本步是否重跑了 chunk)。"""
    from lerobot.utils.control_utils import predict_action

    queue = getattr(policy, "_action_queue", None)
    refill = len(queue) == 0 if queue is not None else False
    started = time.perf_counter()
    tensor = predict_action(observation, policy, device, pre, post, False, task="")
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    action = np.asarray(tensor.detach().cpu().numpy(), dtype=np.float64).ravel()[:7]
    if action.shape != (7,):
        raise RuntimeError(f"策略输出不是 7 维：{action.shape}")
    return action, elapsed_ms, bool(refill)


def wait_fresh_state(
    source, timeout: float, state_timeout: float = STATE_TIMEOUT_S, min_hz: float = 100.0
):
    """等一帧既新鲜、帧率也稳了的 state；返回 (是否等到, 最后一帧)。

    刚 ConnectPort 时 SDK 的帧率估计还没收敛（实测读到过 10/0 Hz），而 `stream_hz` 是模型
    输入，训练里是 190–210，所以不能只看时间戳。
    """
    deadline = time.monotonic() + max(timeout, 0.0)
    last = None
    while time.monotonic() < deadline:
        frame = source.read()
        last = frame
        now = time.time()
        age = max(
            now - float(frame.state_joint_timestamp), now - float(frame.state_gripper_timestamp)
        )
        if (
            0.0 <= age <= state_timeout
            and frame.state_joint_hz >= min_hz
            and frame.state_gripper_hz >= min_hz
        ):
            return True, frame
        time.sleep(0.05)
    return False, last


def stream_detail(frame) -> str:
    if frame is None:
        return "一帧都没读到"
    age = max(
        time.time() - float(frame.state_joint_timestamp),
        time.time() - float(frame.state_gripper_timestamp),
    )
    return (
        f"age={age:.3f} s，{frame.state_joint_hz:.0f}/{frame.state_gripper_hz:.0f} Hz"
    )


# ── 下发 ──────────────────────────────────────────────────────────────────


def joint_commands(values) -> tuple[int, ...]:
    return tuple(round(math.degrees(float(value)) * 1000.0) for value in values[:6])


def send_joints(arm, values) -> None:
    arm.JointCtrl(*joint_commands(values))


def send_gripper(arm, value_m: float, effort: int) -> None:
    raw = round(float(value_m) * 1_000_000.0)
    arm.GripperCtrl(max(raw, 0), effort, 0x03, 0)


def wait_enabled(arm, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(arm.GetArmEnableStatus()):
            return True
        time.sleep(0.1)
    return all(arm.GetArmEnableStatus())


def prepare_control(arm, source, args) -> list[float]:
    """先发当前位姿，再（必要时）使能；返回下发基准（SI，7 维）。"""
    frame = source.read()
    values = [float(value) for value in raw_arm_to_si(frame.state_joints, frame.state_gripper)]

    arm.ModeCtrl(0x01, 0x01, int(args.speed), 0x00)
    send_joints(arm, values)
    send_gripper(arm, values[GRIPPER_INDEX], args.gripper_effort)
    time.sleep(0.2)
    if not all(arm.GetArmEnableStatus()):
        arm.EnablePiper()
        if not wait_enabled(arm):
            raise RuntimeError("使能未全部成功")
    return values


def hold_current(arm, source, args) -> None:
    """停发后把当前实测位姿再发一次，固件保持不打软。"""
    frame = source.read()
    values = [float(value) for value in raw_arm_to_si(frame.state_joints, frame.state_gripper)]
    arm.ModeCtrl(0x01, 0x01, min(int(args.speed), 20), 0x00)
    send_joints(arm, values)


# ── 一集 ──────────────────────────────────────────────────────────────────


@dataclass
class Session:
    args: argparse.Namespace
    policy: object
    pre: object
    post: object
    device: object
    limits: list
    source: object
    arm: object
    grabbers: dict
    jsonl: object
    run_dir: Path
    band: dict | None = None
    window: int = 1


def ask_label(args):
    if args.no_label:
        return None
    if args.label == "success":
        return True
    if args.label == "fail":
        return False
    if not sys.stdin.isatty():
        return None
    try:
        answer = input("本集成功？[y]成功 / [n]失败 / 回车不判：").strip().lower()
    except EOFError:
        return None
    if answer in {"y", "yes"}:
        return True
    if answer in {"n", "no"}:
        return False
    return None


def run_episode(session: Session, episode: int, base_command: list[float] | None) -> dict:
    args = session.args
    period = 1.0 / args.fps
    total_steps = round(args.seconds * args.fps) if args.seconds > 0 else None
    session.policy.reset()

    video = None
    if args.record:
        import cv2

        path = session.run_dir / f"episode{episode}.mp4"
        video = cv2.VideoWriter(
            str(path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            args.fps,
            (args.width * 2, args.height),
        )
        if not video.isOpened():
            raise RuntimeError(f"打不开视频文件：{path}")

    episode_wall = time.time()
    first_stream = None
    last_command = list(base_command) if base_command is not None else None
    last_send = episode_wall
    gripper_sent = None
    gripper_sent_at = 0.0
    window = max(int(session.window), 1)
    hit_positions = [0] * window
    clip_limit_steps = 0
    clip_step_steps = 0
    streak = 0
    max_streak = 0
    late_steps = 0
    refill_steps = 0
    predict_times = []
    action_rows = []
    cmd_rows = []
    steps = 0
    stop_reason = "done"
    stop_detail = None
    started_wall = time.monotonic()

    next_tick = time.monotonic()
    try:
        while True:
            if total_steps is not None and steps >= total_steps:
                break
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            tick_started = time.perf_counter()

            # 顺序不能反：先取相机（第一帧可能要等抓帧线程起来），再读状态快照，
            # 最后取 now。反过来的话，相机等待会被算进 state 的 age，第一步就假 stale。
            frames = {
                name: grabber.latest() for name, grabber in session.grabbers.items()
            }
            arm_frame = session.source.read()
            now_unix = time.time()

            if args.execute:
                elapsed = max(now_unix - episode_wall, 1e-6)
                stream = command_stream(last_command, last_send, steps / elapsed)
            else:
                if first_stream is None:
                    first_stream = overlap_stream(arm_frame)
                stream = (
                    idle_stream(first_stream, episode_wall)
                    if args.action_stream == "idle"
                    else overlap_stream(arm_frame)
                )

            observation, state_age, camera_age = build_observation(
                arm_frame, frames, stream, now_unix, steps / args.fps
            )
            if state_age > args.state_timeout:
                stop_reason = "stale"
                stop_detail = {"state_age": round(state_age, 4), "camera_age": round(camera_age, 4)}
                break
            if camera_age > args.camera_timeout:
                stop_reason = "camera_stale"
                stop_detail = {"state_age": round(state_age, 4), "camera_age": round(camera_age, 4)}
                break

            action, elapsed_ms, refilled = predict(
                session.policy, session.pre, session.post, session.device, observation
            )
            predict_times.append(elapsed_ms)
            if refilled:
                refill_steps += 1
            if elapsed_ms > args.predict_limit_ms:
                stop_reason = "predict_timeout"
                break

            if last_command is None:
                last_command = [float(value) for value in observation["observation.state"]]
            clamped, limit_hits = clamp_limits(action, session.limits)
            if limit_hits:
                clip_limit_steps += 1
            command, step_hits = limit_step(
                clamped, last_command, args.joint_step, args.gripper_step
            )
            if step_hits:
                clip_step_steps += 1
                hit_positions[steps % window] += 1
                streak += 1
                max_streak = max(max_streak, streak)
            else:
                streak = 0
            if streak > args.max_clip_streak:
                stop_reason = "clip_streak"
                break

            action_rows.append([float(value) for value in action])
            cmd_rows.append([float(value) for value in command])
            step_size = (
                max(abs(value - before) for value, before in zip(command[:6], last_command[:6]))
                if last_command is not None
                else 0.0
            )
            last_command = command
            gripper_moved = False
            speed = args.speed
            if args.execute:
                if args.speed_mode == "auto":
                    speed = adaptive_speed(
                        step_size,
                        period,
                        args.max_joint_spd,
                        args.speed_gain,
                        args.speed_min,
                        args.speed,
                    )
                # 速度每拍都可能变，0x151 跟着目标一起发
                session.arm.ModeCtrl(0x01, 0x01, int(speed), 0x00)
                send_joints(session.arm, command)
                target_grip = float(command[GRIPPER_INDEX])
                if args.no_gripper:
                    pass
                elif gripper_sent is None:
                    send_gripper(session.arm, target_grip, args.gripper_effort)
                    gripper_sent, gripper_sent_at, gripper_moved = target_grip, now_unix, True
                else:
                    delta = target_grip - gripper_sent
                    if (
                        abs(delta) >= args.gripper_deadband
                        and now_unix - gripper_sent_at >= args.gripper_interval
                    ):
                        move = math.copysign(min(abs(delta), args.gripper_step), delta)
                        send_gripper(
                            session.arm, gripper_sent + move, args.gripper_effort
                        )
                        gripper_sent += move
                        gripper_sent_at = now_unix
                        gripper_moved = True
                last_send = now_unix

            if video is not None:
                import cv2

                frame = np.concatenate(
                    [frames["external"].image, frames["wrist"].image], axis=1
                )
                video.write(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))

            step_ms = (time.perf_counter() - tick_started) * 1000.0
            row = {
                "episode": episode,
                "i": steps,
                "t": round(now_unix, 6),
                "ep_s": round(steps / args.fps, 4),
                "refill": refilled,
                "predict_ms": round(elapsed_ms, 2),
                "step_ms": round(step_ms, 2),
                "stream_age": [
                    round(float(value), 5)
                    for value in observation["observation.stream_age_s"]
                ],
                "camera_age": [
                    round(float(value), 5)
                    for value in observation["observation.camera_age_s"]
                ],
                "hz": [
                    round(float(value), 1) for value in observation["observation.stream_hz"]
                ],
                "state": [
                    round(float(value), 4) for value in observation["observation.state"]
                ],
                "action": [round(float(value), 4) for value in action],
                "cmd": [round(float(value), 4) for value in command],
                "clip": {"limit": limit_hits, "step": step_hits, "streak": streak},
                "sent": bool(args.execute),
                "speed": speed if args.execute else None,
                "gripper_sent": gripper_moved,
            }
            session.jsonl.write(json.dumps(row, ensure_ascii=False) + "\n")

            steps += 1
            next_tick += period
            now_mono = time.monotonic()
            if next_tick < now_mono:
                # 记跳过的拍数，不是超时次数：一次 150 ms 的 chunk 推理在 30 Hz 下会跳过 4 拍
                late_steps += int((now_mono - next_tick) / period) + 1
                next_tick = now_mono + period
            if steps % 60 == 0 and predict_times:
                rate = steps / max(time.monotonic() - started_wall, 1e-6)
                print(
                    f"[ep {episode}] {steps} 步  {rate:5.1f} Hz  "
                    f"predict p95 {np.percentile(predict_times, 95):.1f} ms",
                    flush=True,
                )
    except KeyboardInterrupt:
        stop_reason = "interrupt"
        if args.execute:
            hold_current(session.arm, session.source, args)
        raise
    finally:
        if video is not None:
            video.release()
        session.jsonl.flush()

    if args.execute and stop_reason != "interrupt":
        hold_current(session.arm, session.source, args)

    duration = time.monotonic() - started_wall
    return {
        "episode": episode,
        "steps": steps,
        "duration_s": round(steps / args.fps, 2),
        "wall_s": round(duration, 2),
        "ach_fps": round(steps / duration, 2) if duration > 0 else 0.0,
        "late_steps": late_steps,
        "refill_steps": refill_steps,
        "predict_ms": {
            "p50": round(float(np.percentile(predict_times, 50)), 2) if predict_times else None,
            "p95": round(float(np.percentile(predict_times, 95)), 2) if predict_times else None,
            "max": round(float(max(predict_times)), 2) if predict_times else None,
        },
        "clip": {
            "limit_steps": clip_limit_steps,
            "step_steps": clip_step_steps,
            "max_streak": max_streak,
            "hit_positions": hit_positions,
        },
        "action": action_statistics(action_rows, session.band) if action_rows else None,
        # 影子只有第一个 chunk 是可判的：之后 state 冻结、episode_time 还在走，属于分布外输入
        "first_chunk": (
            action_statistics(action_rows[:window], session.band) if action_rows else None
        ),
        "cmd": action_statistics(cmd_rows, session.band) if cmd_rows else None,
        "stop_reason": stop_reason,
        "stop_detail": stop_detail,
        "success": ask_label(args),
    }


# ── 会话 ──────────────────────────────────────────────────────────────────


def format_plan(args, checkpoint, dataset_root, limits, mode) -> str:
    chunk = None
    config_path = checkpoint / "config.json"
    if config_path.is_file():
        chunk = json.loads(config_path.read_text(encoding="utf-8")).get("chunk_size")
    n_action = args.n_action_steps if args.n_action_steps is not None else chunk
    if isinstance(n_action, int) and args.fps > 0:
        cadence = f"每 {n_action / args.fps:.2f} s 重规划一次"
    else:
        cadence = "—"
    lines = [
        f"[计划] checkpoint：{checkpoint}",
        f"[计划] 包络数据集：{dataset_root}",
        f"[计划] 模式：{mode}",
        f"[计划] 设备：{args.device}（--plan 不探测 CUDA）",
        f"[计划] 控制：{args.fps:g} Hz，chunk {chunk}，n_action_steps {n_action}（{cadence}）",
        f"[计划] 时长：{args.seconds:g} s/集 × {args.episodes} 集",
        "[计划] 生效限位（训练包络 ∩ 机械限位）：",
        format_limits(limits),
    ]
    if args.plan:
        lines.append("[计划] --plan：只校验，不打开 CAN、不打开相机、不创建运行目录")
    return "\n".join(lines)


def ensure_run_dir(args) -> Path:
    if args.run_dir:
        run_dir = Path(args.run_dir).expanduser()
        run_dir.mkdir(parents=True, exist_ok=True)
        return run_dir
    parent = Path(args.captures_dir).expanduser() if args.captures_dir else Path("captures")
    mode = "rollout" if args.execute else "shadow"
    tag = Path(args.checkpoint).parent.name or "ckpt"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    run_dir = parent / f"{stamp}_infer_{mode}_{tag}"
    index = 1
    while run_dir.exists():
        index += 1
        run_dir = parent / f"{stamp}_infer_{mode}_{tag}_s{index}"
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


def read_current_from_sdk(can: str):  # pragma: no cover - 真机路径
    """只读读一次当前姿态；用于开跑前的姿态偏差提示。"""
    from piper_collect.core import PiperReadOnlySource

    source = PiperReadOnlySource(can)
    source.connect()
    try:
        frame = source.read()
        degrees = [value / 1000.0 for value in frame.state_joints]
        return degrees, frame.state_gripper / 1000.0
    finally:
        source.disconnect()


def dataset_start_pose(dataset_root: Path):
    """数据集每集首帧的均值（度 / mm）；算不出来就返回 None，不阻塞闭环。"""
    try:
        import pose

        return pose.target_from_dataset(str(dataset_root), None)
    except Exception as exc:  # noqa: BLE001 - pyarrow / 缺文件 / 数据集结构都算"算不出来"
        print(f"[警告] 算不出数据集首帧均值：{exc}")
        return None


def confirm_rollout(args, checkpoint, dataset_root, limits, mode) -> bool:
    if args.yes:
        return True
    print(format_plan(args, checkpoint, dataset_root, limits, mode))
    current = None
    try:
        current = read_current_from_sdk(args.can)
    except Exception as exc:  # noqa: BLE001 - CAN 未起、SDK 报错都只降级为警告
        print(f"[警告] 读当前姿态失败：{exc}")
    if current is not None:
        degrees, gripper_mm = current
        print(
            f"[姿态] 当前 {' '.join(f'{value:.1f}' for value in degrees)} °，"
            f"夹爪 {gripper_mm:.1f} mm"
        )
        start = dataset_start_pose(dataset_root)
        if start is not None:
            target_deg, _ = start
            worst = max(abs(a - b) for a, b in zip(degrees, target_deg, strict=True))
            print(f"[姿态] 与数据集首帧均值最大偏差 {worst:.1f}°")
            if worst > POSE_WARN_DEG:
                print(
                    f"[警告] 偏差超过 {POSE_WARN_DEG:g}°，先跑 "
                    "scripts/run/pose.sh --goto --from-dataset <数据集根>",
                    file=sys.stderr,
                )
    try:
        answer = input("输入 ROLLOUT 开始下发，其它取消：")
    except EOFError:
        answer = ""
    if answer.strip().upper() != "ROLLOUT":
        print("[取消] 未收到 ROLLOUT")
        return False
    return True


def run(args) -> int:
    checkpoint = Path(args.checkpoint).expanduser().resolve()
    problems = check_contract(checkpoint)
    if problems:
        raise ConfigError("checkpoint 契约不符：\n  - " + "\n  - ".join(problems))
    limits, dataset_root, stats = resolve_limits(checkpoint, args.dataset)
    action_stats = stats.get("action") or {}
    band = None
    if isinstance(action_stats.get("q01"), list) and isinstance(action_stats.get("q99"), list):
        band = {
            "q01": [float(value) for value in action_stats["q01"]],
            "q99": [float(value) for value in action_stats["q99"]],
        }
    mode = "rollout" if args.execute else "shadow"

    if args.plan:
        print(format_plan(args, checkpoint, dataset_root, limits, mode))
        return 0
    if args.fps < 20 and args.execute:
        print("[警告] 控制频率低于 20 Hz，动作时间尺度会比示范慢，先确认这是有意的")
    if args.execute and not confirm_rollout(args, checkpoint, dataset_root, limits, mode):
        return 1

    import torch

    torch.manual_seed(args.seed)
    np.random.seed(args.seed)

    policy, pre, post, device = load_policy(checkpoint, args)
    run_dir = ensure_run_dir(args)
    print(format_plan(args, checkpoint, dataset_root, limits, mode))
    print(f"[运行] 运行目录：{run_dir}")
    print(
        f"[运行] 设备：{device}；chunk {policy.config.chunk_size}；"
        f"n_action_steps {policy.config.n_action_steps}"
    )

    from piper_collect.core import PiperReadOnlySource

    source = PiperReadOnlySource(args.can)
    source.connect()
    cameras = {}
    grabbers = {}
    jsonl = (run_dir / "infer.jsonl").open("w", encoding="utf-8")
    summary = {
        "schema_version": 1,
        "kind": "infer",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": mode,
        "checkpoint": str(checkpoint),
        "dataset": str(dataset_root),
        "device": str(device),
        "seed": args.seed,
        "fps": args.fps,
        "chunk_size": int(policy.config.chunk_size),
        "n_action_steps": int(policy.config.n_action_steps),
        "action_stream": "command" if args.execute else args.action_stream,
        "speed_mode": args.speed_mode,
        "speed_cap": args.speed,
        "speed_min": args.speed_min,
        "speed_gain": args.speed_gain,
        "max_joint_spd": args.max_joint_spd,
        "dataset_action_band": band,
        "limits": [
            {"name": name, "low": low, "high": high}
            for name, (low, high) in zip(ARM_NAMES, limits, strict=True)
        ],
        "episodes": [],
        "success_rate": None,
        "stop_reason": None,
    }
    exit_code = 0
    try:
        cameras = open_cameras(args)
        for name, camera in cameras.items():
            grabber = CameraGrabber(name, camera, args.camera_fps)
            grabber.start()
            grabbers[name] = grabber
        arm = source.interface
        fresh, fresh_frame = wait_fresh_state(source, args.wait_fresh, args.state_timeout)
        if not fresh:
            raise RuntimeError(
                f"state 流 {args.wait_fresh:g} s 内没等到新鲜且稳定的帧（{stream_detail(fresh_frame)}）："
                "先跑 scripts/check/state.sh 看 CAN 是否在收帧"
            )
        print(f"[运行] state 就绪：{stream_detail(fresh_frame)}")

        base_command = None
        if args.execute:
            base_command = prepare_control(arm, source, args)
            print(
                "[运行] 已发当前位姿并使能；基准指令 "
                + " ".join(f"{value:.3f}" for value in base_command)
            )

        for episode in range(args.episodes):
            print(f"\n[ep {episode + 1}/{args.episodes}] 开始（{mode}）")
            if episode > 0 and args.execute:
                base_command = prepare_control(arm, source, args)
            result = run_episode(
                Session(
                    args=args,
                    policy=policy,
                    pre=pre,
                    post=post,
                    device=device,
                    limits=limits,
                    source=source,
                    arm=arm,
                    grabbers=grabbers,
                    jsonl=jsonl,
                    run_dir=run_dir,
                    band=band,
                    window=int(policy.config.n_action_steps),
                ),
                episode,
                base_command,
            )
            summary["episodes"].append(result)
            print(
                f"[ep {episode + 1}/{args.episodes}] 停：{result['stop_reason']}；"
                f"{result['steps']} 步 / {result['duration_s']} s；"
                f"predict p95 {result['predict_ms']['p95']} ms；"
                f"限幅 {result['clip']['step_steps']} 步；late {result['late_steps']}"
            )
        labeled = [item["success"] for item in summary["episodes"] if item["success"] is not None]
        if labeled:
            summary["success_rate"] = round(
                sum(1 for value in labeled if value) / len(labeled), 4
            )
        summary["stop_reason"] = (
            summary["episodes"][-1]["stop_reason"] if summary["episodes"] else None
        )
        bad = [
            item
            for item in summary["episodes"]
            if item["stop_reason"] not in {"done", "interrupt"}
        ]
        for item in bad:
            detail = item.get("stop_detail") or {}
            print(
                f"[失败] 第 {item['episode'] + 1} 集停于 {item['stop_reason']}"
                f"（{detail}）→ {STOP_HINTS.get(item['stop_reason'], '见 run-infer 的失败处理')}",
                file=sys.stderr,
            )
        exit_code = 1 if bad or not summary["episodes"] else 0
    except KeyboardInterrupt:
        summary["error"] = "interrupt"
        exit_code = 130
        raise
    except Exception as exc:
        summary["error"] = f"{type(exc).__name__}: {exc}"
        exit_code = 1
        raise
    finally:
        for grabber in grabbers.values():
            grabber.close()
        for camera in cameras.values():
            camera.close()
        source.disconnect()
        jsonl.close()
        (run_dir / "infer_summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        labeled = [item["success"] for item in summary["episodes"] if item["success"] is not None]
        if labeled:
            print(
                f"\n[结果] 成功 {sum(1 for value in labeled if value)}/{len(labeled)}；"
                f"摘要：{run_dir / 'infer_summary.json'}"
            )
        else:
            print(f"\n[结果] 摘要：{run_dir / 'infer_summary.json'}")
    return exit_code


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except ConfigError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print(
            "\n[中断] 已停发并保持；臂仍使能，需要松开跑 scripts/run/pose.sh --release",
            file=sys.stderr,
        )
        return 130
    except Exception as exc:  # noqa: BLE001 - 顶层兜底：打印一句就退出，不打 traceback
        print(f"[失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
