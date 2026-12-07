"""ROS 2 bridge between the E.R.A. arm (via the Layer 2 ArmDriver) and the ROS graph.

Publishes
    /joint_states            sensor_msgs/JointState   measured angles (rad), at `rate_hz`
    ~/watchdog               std_msgs/Bool            True when the firmware's safety watchdog has tripped

Subscribes
    ~/joint_command          sensor_msgs/JointState   direct position targets (rad), any subset of joints

Action server
    ~/follow_joint_trajectory  control_msgs/FollowJointTrajectory
        Linearly interpolates the trajectory and streams targets at `rate_hz`.
        This is the interface MoveIt's simple controller manager expects.

Parameters
    port        (str,   "/dev/ttyUSB0")  serial port of the ESP32
    baud        (int,   115200)
    use_mock    (bool,  False)           run against era_arm's FakeArm, no hardware needed
    rate_hz     (float, 50.0)            matches the firmware's control loop
    clamp       (bool,  True)            clamp out-of-range targets instead of rejecting them

Safety note: the firmware stops the arm if no command arrives for 500 ms. This node
does NOT resend commands just to keep the watchdog quiet — if nothing upstream is
commanding the arm, letting the watchdog stop it is the safe behaviour.
"""

from __future__ import annotations

import threading
import time

import rclpy
from control_msgs.action import FollowJointTrajectory
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import JointState
from std_msgs.msg import Bool

from era_arm.driver.arm import ArmDriver
from era_arm_ros.conversions import (
    ROS_JOINT_NAMES,
    TrajectorySampler,
    deg_to_rad,
    merge_named_positions,
    rad_to_deg,
)


def _duration_to_s(d) -> float:
    return d.sec + d.nanosec * 1e-9


class EraArmBridge(Node):
    def __init__(self):
        super().__init__("era_arm_bridge")

        self.declare_parameter("port", "/dev/ttyUSB0")
        self.declare_parameter("baud", 115200)
        self.declare_parameter("use_mock", False)
        self.declare_parameter("rate_hz", 50.0)
        self.declare_parameter("clamp", True)

        port = self.get_parameter("port").value
        baud = int(self.get_parameter("baud").value)
        use_mock = bool(self.get_parameter("use_mock").value)
        clamp = bool(self.get_parameter("clamp").value)
        self._period = 1.0 / float(self.get_parameter("rate_hz").value)

        if use_mock:
            from era_arm.driver.mock import FakeArm

            self._arm = ArmDriver(FakeArm(), clamp=clamp)
            self.get_logger().info("Using mock arm (FakeArm) — no hardware.")
        else:
            self._arm = ArmDriver.open(port, baud=baud, clamp=clamp)
            self.get_logger().info(f"Opened arm on {port} @ {baud} baud.")

        # The driver is not thread-safe; the state timer and the trajectory
        # executor run on different threads, so every driver call takes this lock.
        self._lock = threading.Lock()
        with self._lock:
            state = self._arm.read_state()
        self._last_measured_deg = list(state.angles)
        self._target_deg = list(state.angles)  # hold where we are until told otherwise
        self._active_goal = None

        cb = ReentrantCallbackGroup()
        self._js_pub = self.create_publisher(JointState, "joint_states", 10)
        self._wd_pub = self.create_publisher(Bool, "~/watchdog", 10)
        self.create_subscription(JointState, "~/joint_command", self._on_command, 10, callback_group=cb)
        self.create_timer(self._period, self._publish_state, callback_group=cb)
        self._action = ActionServer(
            self,
            FollowJointTrajectory,
            "~/follow_joint_trajectory",
            execute_callback=self._execute_trajectory,
            goal_callback=self._on_goal,
            cancel_callback=lambda _goal: CancelResponse.ACCEPT,
            callback_group=cb,
        )

    # ------------------------------------------------------------------ state

    def _publish_state(self):
        try:
            with self._lock:
                state = self._arm.read_state()
        except Exception as exc:  # serial hiccup: log and try again next tick
            self.get_logger().warn(f"read_state failed: {exc}", throttle_duration_sec=2.0)
            return
        self._last_measured_deg = list(state.angles)

        msg = JointState()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.name = list(ROS_JOINT_NAMES)
        msg.position = deg_to_rad(state.angles)
        self._js_pub.publish(msg)
        self._wd_pub.publish(Bool(data=bool(state.watchdog)))

    def _send(self, targets_deg) -> bool:
        try:
            with self._lock:
                self._arm.send_targets(targets_deg)
        except ValueError as exc:  # out of range with clamp=False, or bad count
            self.get_logger().error(f"rejected target {targets_deg}: {exc}")
            return False
        self._target_deg = list(targets_deg)
        return True

    # ------------------------------------------------------- direct commands

    def _on_command(self, msg: JointState):
        if self._active_goal is not None:
            self.get_logger().warn("Ignoring joint_command while a trajectory is executing.")
            return
        try:
            targets = merge_named_positions(msg.name, msg.position, self._target_deg)
        except ValueError as exc:
            self.get_logger().error(f"bad joint_command: {exc}")
            return
        self._send(targets)

    # ------------------------------------------------------------ trajectories

    def _on_goal(self, goal_request) -> GoalResponse:
        unknown = [n for n in goal_request.trajectory.joint_names if n not in ROS_JOINT_NAMES]
        if unknown:
            self.get_logger().error(f"Rejecting trajectory with unknown joints: {unknown}")
            return GoalResponse.REJECT
        if self._active_goal is not None:
            self.get_logger().warn("Rejecting trajectory: another one is executing.")
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def _execute_trajectory(self, goal_handle):
        traj = goal_handle.request.trajectory
        result = FollowJointTrajectory.Result()
        try:
            sampler = TrajectorySampler(
                traj.joint_names,
                [(_duration_to_s(p.time_from_start), list(p.positions)) for p in traj.points],
                start_deg=self._last_measured_deg,
            )
        except ValueError as exc:
            goal_handle.abort()
            result.error_code = FollowJointTrajectory.Result.INVALID_GOAL
            result.error_string = str(exc)
            return result

        self._active_goal = goal_handle
        try:
            start = time.monotonic()
            feedback = FollowJointTrajectory.Feedback()
            feedback.joint_names = list(ROS_JOINT_NAMES)
            while True:
                if goal_handle.is_cancel_requested:
                    self._send(self._last_measured_deg)  # stop where we are
                    goal_handle.canceled()
                    return result
                t = time.monotonic() - start
                target = sampler.sample(t)
                if not self._send(target):
                    goal_handle.abort()
                    result.error_code = FollowJointTrajectory.Result.INVALID_JOINTS
                    result.error_string = "target rejected by driver (out of joint limits?)"
                    return result

                feedback.desired.positions = deg_to_rad(target)
                feedback.actual.positions = deg_to_rad(self._last_measured_deg)
                feedback.error.positions = [
                    d - a for d, a in zip(feedback.desired.positions, feedback.actual.positions)
                ]
                goal_handle.publish_feedback(feedback)

                if t >= sampler.duration_s:
                    break
                time.sleep(self._period)
        finally:
            self._active_goal = None

        goal_handle.succeed()
        result.error_code = FollowJointTrajectory.Result.SUCCESSFUL
        return result

    # ----------------------------------------------------------------- teardown

    def destroy_node(self):
        try:
            with self._lock:
                self._arm.close()
        finally:
            super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = EraArmBridge()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
