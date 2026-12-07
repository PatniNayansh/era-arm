"""Pure-Python helpers shared by the ROS 2 nodes.

Nothing in here imports rclpy, so it can be unit-tested with plain pytest on any
machine (including CI) without a ROS install.

Unit convention:
    * The era_arm driver (Layer 2) speaks DEGREES, index-ordered J0..J5.
    * ROS speaks RADIANS, addressed by joint NAME.
Every conversion between the two worlds goes through this module so the mapping
lives in exactly one place.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass

from era_arm.driver.protocol import JOINT_LIMITS_DEG, JOINT_NAMES, NUM_JOINTS

# ROS joint names, index-aligned with the driver's J0..J5. Prefixed so they can't
# collide with another robot's joints in a shared TF tree. Must match the URDF.
ROS_JOINT_NAMES = tuple(f"era_{name}_joint" for name in JOINT_NAMES)

# Joint limits in radians, same order. Used by the URDF check in the tests.
JOINT_LIMITS_RAD = tuple((math.radians(lo), math.radians(hi)) for lo, hi in JOINT_LIMITS_DEG)


def deg_to_rad(values):
    return [math.radians(v) for v in values]


def rad_to_deg(values):
    return [math.degrees(v) for v in values]


def merge_named_positions(names, positions_rad, current_deg):
    """Overlay a (possibly partial) named command onto the current 6 targets.

    `names`/`positions_rad` come from a ROS message (any order, any subset).
    `current_deg` is the last full 6-joint target in degrees; joints the message
    doesn't mention keep their current target. Returns a new list in degrees.
    Raises ValueError on an unknown joint name or a names/positions mismatch.
    """
    if len(names) != len(positions_rad):
        raise ValueError(f"{len(names)} names but {len(positions_rad)} positions")
    if len(current_deg) != NUM_JOINTS:
        raise ValueError(f"expected {NUM_JOINTS} current targets, got {len(current_deg)}")
    merged = list(current_deg)
    for name, pos in zip(names, positions_rad):
        try:
            idx = ROS_JOINT_NAMES.index(name)
        except ValueError:
            raise ValueError(f"unknown joint {name!r}; expected one of {ROS_JOINT_NAMES}") from None
        merged[idx] = math.degrees(pos)
    return merged


@dataclass
class TrajectoryPoint:
    time_s: float          # seconds from the start of the trajectory
    positions_deg: list    # full 6-joint target, degrees, J0..J5 order


class TrajectorySampler:
    """Linear interpolation over a joint trajectory, sampled at any time t.

    Built from a ROS JointTrajectory's joint_names + points (radians), it expands
    each point to a full 6-joint target (filling unmentioned joints from
    `start_deg`) and prepends the start pose at t=0, so motion always begins from
    where the arm currently is instead of jumping to the first waypoint.
    """

    def __init__(self, joint_names, points, start_deg):
        """`points` is an iterable of (time_from_start_s, positions_rad) pairs."""
        start_deg = list(start_deg)
        self._points = [TrajectoryPoint(0.0, start_deg)]
        last = start_deg
        for t, positions_rad in points:
            if t < self._points[-1].time_s:
                raise ValueError("trajectory points must be in non-decreasing time order")
            full = merge_named_positions(joint_names, positions_rad, last)
            self._points.append(TrajectoryPoint(float(t), full))
            last = full
        self._times = [p.time_s for p in self._points]

    @property
    def duration_s(self) -> float:
        return self._times[-1]

    @property
    def final_deg(self) -> list:
        return list(self._points[-1].positions_deg)

    def sample(self, t: float) -> list:
        """Target (degrees, J0..J5) at time t, clamped to the trajectory's ends."""
        if t <= 0.0:
            return list(self._points[0].positions_deg)
        if t >= self.duration_s:
            return self.final_deg
        i = bisect_right(self._times, t)  # first point strictly after t
        a, b = self._points[i - 1], self._points[i]
        span = b.time_s - a.time_s
        frac = 0.0 if span <= 0 else (t - a.time_s) / span
        return [pa + frac * (pb - pa) for pa, pb in zip(a.positions_deg, b.positions_deg)]
