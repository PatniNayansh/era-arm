"""Tests for the ROS 2 package's pure-Python parts (no rclpy needed).

Covers the deg/rad + name mapping, trajectory interpolation, and a consistency
check that the URDF's joint names and limits match the driver's protocol.py.
The rclpy node itself is exercised on a machine with ROS 2 installed.
"""

import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROS_PKG = Path(__file__).resolve().parents[1] / "ros2" / "era_arm_ros"
sys.path.insert(0, str(ROS_PKG))

from era_arm.driver.protocol import JOINT_LIMITS_DEG, NUM_JOINTS  # noqa: E402
from era_arm_ros.conversions import (  # noqa: E402
    JOINT_LIMITS_RAD,
    ROS_JOINT_NAMES,
    TrajectorySampler,
    deg_to_rad,
    merge_named_positions,
    rad_to_deg,
)


def test_joint_names_cover_all_joints():
    assert len(ROS_JOINT_NAMES) == NUM_JOINTS
    assert ROS_JOINT_NAMES[0] == "era_base_joint"
    assert ROS_JOINT_NAMES[-1] == "era_gripper_joint"


def test_deg_rad_round_trip():
    angles = [-180.0, -90.0, 0.0, 45.5, 90.0, 180.0]
    assert rad_to_deg(deg_to_rad(angles)) == pytest.approx(angles)
    assert deg_to_rad([180.0])[0] == pytest.approx(math.pi)


def test_merge_partial_command_keeps_other_joints():
    current = [0.0, 10.0, 20.0, 30.0, 90.0, 45.0]
    out = merge_named_positions(["era_elbow_joint"], [math.radians(-40.0)], current)
    assert out == pytest.approx([0.0, 10.0, -40.0, 30.0, 90.0, 45.0])
    assert current[2] == 20.0  # input not mutated


def test_merge_rejects_unknown_joint_and_length_mismatch():
    current = [0.0] * NUM_JOINTS
    with pytest.raises(ValueError, match="unknown joint"):
        merge_named_positions(["elbow"], [0.0], current)
    with pytest.raises(ValueError, match="names but"):
        merge_named_positions(["era_elbow_joint"], [0.0, 1.0], current)


def test_sampler_starts_at_current_pose_and_interpolates():
    start = [0.0] * NUM_JOINTS
    sampler = TrajectorySampler(
        ["era_base_joint", "era_shoulder_joint"],
        [(1.0, [math.radians(90.0), math.radians(30.0)]),
         (3.0, [math.radians(-90.0), math.radians(30.0)])],
        start_deg=start,
    )
    assert sampler.duration_s == 3.0
    assert sampler.sample(0.0) == pytest.approx(start)
    assert sampler.sample(0.5)[:2] == pytest.approx([45.0, 15.0])
    assert sampler.sample(2.0)[:2] == pytest.approx([0.0, 30.0])
    assert sampler.sample(99.0)[:2] == pytest.approx([-90.0, 30.0])
    assert sampler.sample(2.0)[2:] == pytest.approx([0.0] * 4)  # untouched joints hold


def test_sampler_rejects_out_of_order_points():
    with pytest.raises(ValueError, match="time order"):
        TrajectorySampler(["era_base_joint"], [(2.0, [0.0]), (1.0, [0.0])], [0.0] * NUM_JOINTS)


def test_sampler_handles_repeated_timestamps():
    sampler = TrajectorySampler(
        ["era_base_joint"], [(1.0, [0.0]), (1.0, [math.radians(10.0)])], [0.0] * NUM_JOINTS
    )
    assert sampler.sample(1.0)[0] == pytest.approx(10.0)


def test_urdf_matches_driver_protocol():
    tree = ET.parse(ROS_PKG / "urdf" / "era_arm.urdf")
    moving = {
        j.get("name"): j
        for j in tree.getroot().iter("joint")
        if j.get("type") == "revolute"
    }
    assert set(moving) == set(ROS_JOINT_NAMES)
    for name, (lo, hi) in zip(ROS_JOINT_NAMES, JOINT_LIMITS_RAD):
        limit = moving[name].find("limit")
        assert float(limit.get("lower")) == pytest.approx(lo, abs=1e-4), name
        assert float(limit.get("upper")) == pytest.approx(hi, abs=1e-4), name
    assert len(JOINT_LIMITS_RAD) == len(JOINT_LIMITS_DEG)


def test_bridge_node_is_valid_python():
    # Can't import it without rclpy, but make sure it at least compiles.
    src = (ROS_PKG / "era_arm_ros" / "bridge_node.py").read_text()
    compile(src, "bridge_node.py", "exec")
