# ROS 2 integration (`era_arm_ros`)

A ROS 2 package that puts the E.R.A. arm on the ROS graph. It sits **on top of the
Layer 2 `ArmDriver`**. It does not replace the six-layer stack or the LeRobot
workflow, and it talks to the same firmware over the same serial protocol.

```
             ROS 2 graph                               this repo
 ┌──────────────────────────────┐      ┌──────────────────────────────────┐
 │ RViz / MoveIt / your nodes   │      │ era_arm_ros/bridge_node.py       │
 │   /joint_states  ◀───────────┼──────┤   ArmDriver (Layer 2, degrees)   │
 │   ~/joint_command ───────────┼─────▶│        │ serial, 115200 baud     │
 │   ~/follow_joint_trajectory ─┼─────▶│        ▼                         │
 │ robot_state_publisher (TF)   │      │   ESP32-S3 firmware (Layer 1)    │
 └──────────────────────────────┘      └──────────────────────────────────┘
```

## What's in the package

| Path | What it does |
| --- | --- |
| `era_arm_ros/bridge_node.py` | The `era_arm_bridge` node. It publishes `/joint_states` at 50 Hz and takes direct position commands on `~/joint_command`. It also runs a `FollowJointTrajectory` action server (the interface MoveIt uses), which interpolates trajectories and streams targets at 50 Hz. |
| `era_arm_ros/conversions.py` | Pure-Python mapping: degrees ↔ radians, J0..J5 index ↔ ROS joint name, and trajectory interpolation. It has no rclpy dependency and is unit-tested in `tests/test_ros.py`. |
| `urdf/era_arm.urdf` | Kinematic model for TF, RViz and planning. Joint names and limits are tested against `protocol.py`. **Link lengths are placeholders**: measure the arm and update every value marked `MEASURE`. |
| `launch/bridge.launch.py` | Starts the bridge and `robot_state_publisher`, with optional RViz. |
| `launch/display.launch.py` | Shows the URDF in RViz with joint sliders. Needs no hardware. |
| `config/bridge.yaml` | Default node parameters (port, rate, clamping). |

Joint names: `era_base_joint`, `era_shoulder_joint`, `era_elbow_joint`,
`era_wrist_pitch_joint`, `era_wrist_roll_joint`, `era_gripper_joint` (J0..J5).
All ROS-side angles are in **radians**. The driver and firmware stay in degrees.

## Setup (Ubuntu 24.04 → ROS 2 Jazzy)

Jazzy is the ROS 2 LTS release for Ubuntu 24.04. It uses the system Python 3.12,
the same version this repo pins.

```bash
# 1. Install ROS 2 Jazzy (desktop) — see docs.ros.org for the apt repo setup
sudo apt install ros-jazzy-desktop ros-jazzy-control-msgs \
                 ros-jazzy-joint-state-publisher-gui python3-colcon-common-extensions python3-serial

# 2. Build the package in a colcon workspace (symlink the package in, don't copy)
mkdir -p ~/era_ws/src && ln -s ~/era-arm/ros2/era_arm_ros ~/era_ws/src/era_arm_ros
cd ~/era_ws && source /opt/ros/jazzy/setup.bash && colcon build --symlink-install
source install/setup.bash

# 3. The bridge imports the core `era_arm` package, so put the repo on ROS's Python path
export PYTHONPATH="$HOME/era-arm:$PYTHONPATH"
```

ROS runs on the system Python, not the uv venv. That's why step 3 exports
`PYTHONPATH` instead of activating `.venv`.

## Run it

```bash
# Check the model, with no hardware
ros2 launch era_arm_ros display.launch.py

# Full pipeline against the mock arm (FakeArm), with RViz
ros2 launch era_arm_ros bridge.launch.py use_mock:=true rviz:=true

# Real arm
ros2 launch era_arm_ros bridge.launch.py port:=/dev/ttyUSB0 rviz:=true
```

Poke at it from another terminal:

```bash
ros2 topic echo /joint_states

# Move the elbow to -0.5 rad (any subset of joints; the others hold)
ros2 topic pub --once /era_arm_bridge/joint_command sensor_msgs/msg/JointState \
  "{name: [era_elbow_joint], position: [-0.5]}"

# Two-waypoint trajectory through the action server
ros2 action send_goal /era_arm_bridge/follow_joint_trajectory \
  control_msgs/action/FollowJointTrajectory \
  "{trajectory: {joint_names: [era_base_joint, era_shoulder_joint],
    points: [{positions: [0.5, 0.3], time_from_start: {sec: 2}},
             {positions: [-0.5, 0.0], time_from_start: {sec: 4}}]}}"
```

## Behaviour and safety

- **Starts by holding.** On startup the bridge reads the current pose and does not move.
- **Trajectories start from the measured pose.** The first segment interpolates
  from where the arm is, so it never jumps to the first waypoint.
- **Clamping is on by default** (`clamp: true`): out-of-range targets are pulled to
  the joint limits in `protocol.py`. Set it to false to reject them instead.
- **Cancelling a trajectory** commands the last measured pose, so the arm stops in place.
- **The firmware watchdog is left alone.** If nothing commands the arm for 500 ms, the
  firmware stops it, and the bridge reports that on `~/watchdog`. The bridge
  deliberately does not resend commands just to keep the arm "alive".
- One motion source at a time: `~/joint_command` is ignored while a trajectory runs.

## Not done yet

- **Real URDF geometry.** Measure link lengths and joint offsets, or export them
  from CAD with meshes.
- **MoveIt 2 config.** Generate it with the MoveIt Setup Assistant from this URDF.
  Point its controller at `/era_arm_bridge/follow_joint_trajectory`, a
  `FollowJointTrajectory` interface.
- **Closed-loop correction.** Position control is still open-loop on the MCU.
  Encoders only read back the measured pose; see `docs/decisions.md`.
- **ros2_control.** A `hardware_interface::SystemInterface` plugin (C++) would
  replace the bridge node, if tighter controller integration is ever needed.
