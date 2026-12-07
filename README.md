# E.R.A. — a low-cost 6-DOF robot arm that learns by imitation

`era-arm` is a 6-joint robot arm plus the software to teach it tasks from
demonstration: teleoperate the arm → record demos → train a policy (ACT → SmolVLA
→ GR00T) → run the policy on the arm. Built bottom-up as six layers, each usable
and tested on its own.

## Architecture (six layers)

| Layer | Package | Role | Status |
|---|---|---|---|
| **L1** firmware | `firmware/` | ESP32-S3: drives 4 steppers + 2 servos, reads 5 AS5600 encoders, 50 Hz loop | scaffold (compiles; not flashed) |
| **L2** driver | `era_arm/driver/` | Python serial link to the ESP32 (protocol, `ArmDriver`) | complete, tested |
| **L3** robot | `era_arm/robot/` | arm + cameras → one observation/action interface | complete, tested |
| **L4** teleop | `era_arm/teleop/` | drive the arm, record demonstrations | complete, tested |
| **L5** train | `era_arm/train/` | train policies via LeRobot | CLI wrapper (needs GPU) |
| **L6** eval | `era_arm/eval/` | run a trained policy on the arm | complete, tested |
| ROS 2 | `ros2/era_arm_ros/` | ROS 2 Jazzy bridge (`/joint_states`, `FollowJointTrajectory`), URDF, launch files | conversion + trajectory logic tested in CI; node needs a ROS 2 machine; URDF geometry placeholder |

Each layer has its own README with details; design rationale lives in
[`docs/decisions.md`](docs/decisions.md).

## Quickstart

```bash
./setup.sh                 # system deps + uv + pinned Python 3.12 (first time)
uv sync                    # create the project environment
uv run pytest              # run the full test suite
```

Try the layers with **no hardware** (everything runs against mocks):

```bash
uv run python -m era_arm.driver.demo        # L2: send poses, read state
uv run python -m era_arm.teleop.demo_record # L4: record an episode
uv run python -m era_arm.eval.demo_rollout  # L6: run a policy rollout
uv run python -m era_arm.train.train --dataset demo --dry-run  # L5: show the train command
```

## Optional extras (per machine)

Heavy/hardware deps are opt-in to keep the core light:

```bash
uv sync --extra camera   # OpenCV, for real USB cameras (native Ubuntu)
uv sync --extra teleop   # pynput, for keyboard teleop
uv sync --extra train    # LeRobot + torch, on the CUDA GPU box
```

## Real ML workflow (LeRobot)

The stack conforms to LeRobot's `Robot` interface: `EraArmRobot` uses flat
`{"<joint>.pos": ...}` observation/action dicts, and `LeRobotEraArm`
(`era_arm/robot/lerobot_robot.py`) is a registered `Robot` subclass, so LeRobot's
CLIs drive the physical arm end-to-end:

```bash
uv sync --extra train                                            # LeRobot + torch (GPU box)

lerobot-teleoperate --robot.type=era_arm --robot.port=/dev/era-arm ...      # drive it
lerobot-record      --robot.type=era_arm --robot.port=/dev/era-arm \        # collect demos
                    --dataset.repo_id=you/era-arm-pick --dataset.num_episodes=30
uv run python -m era_arm.train.train --dataset you/era-arm-pick --policy act # train ACT
uv run python -m era_arm.eval.evaluate --checkpoint outputs/.../last \       # run on arm
                    --port /dev/era-arm --dataset you/era-arm-eval
```

The Python layers (`teleop`/`train`/`eval`) wrap these commands and add mock-testable
loops for offline development. See each layer's README for details.

## Going to real hardware

The software is built and tested against mocks. To run on the physical arm:
flash the firmware, then swap the mock for real I/O — `ArmDriver.open("/dev/era-arm")`
instead of `FakeArm()`, and `OpenCVCamera(...)` instead of `MockCamera()`. Calibrate
joint limits (`era_arm/driver/protocol.py`) and encoder offsets
(`scripts/calibrate.py`) once wired. See `docs/decisions.md` for the WSL→native-Ubuntu
plan (USB cameras need native Ubuntu).

## ROS 2

The arm can also be driven from ROS 2 (Jazzy on Ubuntu 24.04). ROS is optional: the
`era_arm_ros` package sits on top of the Layer 2 `ArmDriver`, so the firmware, the
serial protocol and the LeRobot workflow are unchanged.

### What was added

| Piece | Path | What it does |
|---|---|---|
| Bridge node | `ros2/era_arm_ros/era_arm_ros/bridge_node.py` | `era_arm_bridge`: publishes `/joint_states` at 50 Hz, takes direct position commands on `~/joint_command`, serves a `FollowJointTrajectory` action (the interface MoveIt uses), reports the firmware watchdog on `~/watchdog`. `use_mock:=true` runs it against `FakeArm`. |
| Conversions | `ros2/era_arm_ros/era_arm_ros/conversions.py` | Degrees ↔ radians, J0..J5 ↔ ROS joint names, partial-command merging and linear trajectory interpolation. No `rclpy` import, so it runs under plain pytest. |
| URDF | `ros2/era_arm_ros/urdf/era_arm.urdf` | 6 revolute joints with names and limits matching `protocol.py`. Link lengths are placeholders (marked `MEASURE`). |
| Launch files | `ros2/era_arm_ros/launch/` | `bridge.launch.py` (bridge + `robot_state_publisher`, optional RViz) and `display.launch.py` (URDF in RViz with joint sliders). |
| Config | `ros2/era_arm_ros/config/bridge.yaml`, `rviz/era_arm.rviz` | Default node parameters and an RViz layout. |
| Packaging | `package.xml`, `setup.py`, `setup.cfg` | `ament_python` package, built with `colcon`. |
| Tests | `tests/test_ros.py` | 9 tests for the conversions, the trajectory sampler and URDF ↔ `protocol.py` consistency. |
| Docs | [`ros2/README.md`](ros2/README.md), `docs/decisions.md` | Setup, usage, safety behaviour, and why this is a bridge node rather than `ros2_control`. |

### What has been verified

The ROS-independent logic needs no ROS install and runs in CI (pull requests and `main`):

```console
$ uv run pytest tests/test_ros.py -v
tests/test_ros.py::test_joint_names_cover_all_joints PASSED
tests/test_ros.py::test_deg_rad_round_trip PASSED
tests/test_ros.py::test_merge_partial_command_keeps_other_joints PASSED
tests/test_ros.py::test_merge_rejects_unknown_joint_and_length_mismatch PASSED
tests/test_ros.py::test_sampler_starts_at_current_pose_and_interpolates PASSED
tests/test_ros.py::test_sampler_rejects_out_of_order_points PASSED
tests/test_ros.py::test_sampler_handles_repeated_timestamps PASSED
tests/test_ros.py::test_urdf_matches_driver_protocol PASSED
tests/test_ros.py::test_bridge_node_is_valid_python PASSED
============================== 9 passed in 0.01s ===============================

$ uv run pytest -q
53 passed in 0.34s
```

The data path the bridge uses (ROS radians → trajectory sampler → `ArmDriver` →
mock firmware → radians back) also runs without ROS. This sends the two-waypoint
trajectory from [`ros2/README.md`](ros2/README.md) through the mock arm:

```bash
PYTHONPATH=ros2/era_arm_ros uv run python - <<'EOF'
from era_arm.driver.arm import ArmDriver
from era_arm.driver.mock import FakeArm
from era_arm_ros.conversions import TrajectorySampler, deg_to_rad

arm = ArmDriver(FakeArm(), clamp=True)
traj = TrajectorySampler(
    ["era_base_joint", "era_shoulder_joint"],
    [(2.0, [0.5, 0.3]), (4.0, [-0.5, 0.0])],
    start_deg=arm.read_state().angles,
)
for t in (0.0, 1.0, 2.0, 3.0, 4.0):
    arm.send_targets(traj.sample(t))
    rad = deg_to_rad(arm.read_state().angles)
    print(f"t={t:.0f}s  base={rad[0]:+.3f}  shoulder={rad[1]:+.3f}  (rad)")
EOF
```

```text
t=0s  base=+0.000  shoulder=+0.000  (rad)
t=1s  base=+0.250  shoulder=+0.150  (rad)
t=2s  base=+0.499  shoulder=+0.300  (rad)
t=3s  base=+0.000  shoulder=+0.150  (rad)
t=4s  base=-0.499  shoulder=+0.000  (rad)
```

Motion starts from the measured pose and interpolates linearly between waypoints.
(0.499 rather than 0.500 is the serial protocol's rounding of degrees.)

### What still needs a ROS 2 machine or the arm

| Check | Needs | Status |
|---|---|---|
| Conversions, trajectory sampling, URDF ↔ protocol consistency | nothing (pytest) | passing, in CI |
| Driver round trip through the mock arm | nothing (snippet above) | passing |
| `colcon build` of `era_arm_ros` | ROS 2 Jazzy | no captured run in this repo yet |
| Bridge node on the ROS graph with `use_mock:=true` (`/joint_states`, `~/joint_command`, trajectory action, RViz) | ROS 2 Jazzy | no captured run in this repo yet |
| Bridge driving the physical arm | ROS 2 Jazzy + flashed firmware | not done (firmware not flashed) |
| MoveIt 2 planning | MoveIt config + measured URDF | not done |

`bridge_node.py` imports `rclpy`, so CI only checks that it compiles; it is not
executed there. To run the node checks on Ubuntu 24.04, follow the setup in
[`ros2/README.md`](ros2/README.md), then:

```bash
ros2 launch era_arm_ros bridge.launch.py use_mock:=true rviz:=true
ros2 topic hz /joint_states        # expect ~50 Hz
```
