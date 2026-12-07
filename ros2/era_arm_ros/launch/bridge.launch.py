"""Bring up the real (or mock) arm: bridge node + robot_state_publisher, optional RViz.

    ros2 launch era_arm_ros bridge.launch.py                      # real arm on /dev/ttyUSB0
    ros2 launch era_arm_ros bridge.launch.py port:=/dev/ttyACM0
    ros2 launch era_arm_ros bridge.launch.py use_mock:=true rviz:=true
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description():
    share = get_package_share_directory("era_arm_ros")
    with open(os.path.join(share, "urdf", "era_arm.urdf")) as f:
        robot_description = f.read()

    port = LaunchConfiguration("port")
    use_mock = LaunchConfiguration("use_mock")
    rviz = LaunchConfiguration("rviz")

    return LaunchDescription([
        DeclareLaunchArgument("port", default_value="/dev/ttyUSB0"),
        DeclareLaunchArgument("use_mock", default_value="false"),
        DeclareLaunchArgument("rviz", default_value="false"),
        Node(
            package="robot_state_publisher",
            executable="robot_state_publisher",
            parameters=[{"robot_description": robot_description}],
        ),
        Node(
            package="era_arm_ros",
            executable="bridge",
            name="era_arm_bridge",
            output="screen",
            parameters=[
                os.path.join(share, "config", "bridge.yaml"),
                {
                    "port": port,
                    "use_mock": ParameterValue(use_mock, value_type=bool),
                },
            ],
        ),
        Node(
            package="rviz2",
            executable="rviz2",
            arguments=["-d", os.path.join(share, "rviz", "era_arm.rviz")],
            condition=IfCondition(rviz),
        ),
    ])
