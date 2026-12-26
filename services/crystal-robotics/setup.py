from glob import glob

from setuptools import find_packages, setup

package_name = "crystal_robotics"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(where="src"),
    package_dir={"": "src"},
    data_files=[
        ("share/ament_index/resource_index/packages", [f"resource/{package_name}"]),
        (f"share/{package_name}", ["package.xml"]),
        (f"share/{package_name}/launch", glob("simulation/launch/*.launch.py")),
        (f"share/{package_name}/simulation", glob("simulation/*.yaml")),
        (f"share/{package_name}/simulation/worlds", glob("simulation/worlds/*")),
        (
            f"share/{package_name}/simulation/models/asymmetric_pyramid",
            glob("simulation/models/asymmetric_pyramid/*"),
        ),
    ],
    entry_points={
        "console_scripts": [
            "crystal-robotics-localizer=crystal_robotics.ros2_node:main",
            "crystal-robotics-pick-worker=crystal_robotics.ros2_pick_node:main",
            "crystal-robotics-pick-benchmark=crystal_robotics.benchmark:main",
        ],
    },
    zip_safe=False,
)
