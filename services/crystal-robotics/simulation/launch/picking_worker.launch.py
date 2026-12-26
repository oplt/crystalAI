import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription, SetEnvironmentVariable
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    package_share = get_package_share_directory("crystal_robotics")
    gazebo_share = get_package_share_directory("ros_gz_sim")
    simulation_dir = os.path.join(package_share, "simulation")
    models_dir = os.path.join(simulation_dir, "models")
    world_path = os.path.join(simulation_dir, "worlds", "panda_table_pick.sdf")
    world = IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(gazebo_share, "launch", "gz_sim.launch.py")
        ),
        launch_arguments={"gz_args": f"-r -v 3 {world_path}"}.items(),
    )
    bridge = Node(
        package="ros_gz_bridge",
        executable="parameter_bridge",
        name="picking_camera_bridge",
        parameters=[
            {
                "config_file": os.path.join(simulation_dir, "bridge.yaml"),
                "override_timestamps_with_wall_time": True,
            }
        ],
        output="screen",
    )
    pose_service_bridge = Node(
        package="ros_gz_bridge",
        executable="parameter_bridge",
        name="picking_pose_service_bridge",
        arguments=[
            "/world/panda_table/set_pose@ros_gz_interfaces/srv/SetEntityPose"
        ],
        remappings=[
            (
                "/world/panda_table/set_pose",
                "/simulation/world/panda_table/set_pose",
            )
        ],
        output="screen",
    )
    worker = Node(
        package="crystal_robotics",
        executable="crystal-robotics-pick-worker",
        name="picking_worker",
        namespace="simulation",
        parameters=[os.path.join(simulation_dir, "picking.yaml")],
        output="screen",
    )
    return LaunchDescription(
        [
            SetEnvironmentVariable(
                "GZ_SIM_RESOURCE_PATH",
                os.pathsep.join(
                    [
                        models_dir,
                        os.environ.get("GZ_SIM_RESOURCE_PATH", ""),
                    ]
                ),
            ),
            world,
            bridge,
            pose_service_bridge,
            worker,
        ]
    )
