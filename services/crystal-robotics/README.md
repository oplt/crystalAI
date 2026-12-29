# Crystal Robotics (ROS 2, simulation-first)

This is a separate ROS 2 package and Python environment. ROS dependencies are
declared in `package.xml`; the normal FastAPI and `crystal-runtime` environments
do not install or import ROS packages. The supported ROS distribution is Jazzy
(Python 3.12). The package includes a simulation-only MoveIt/Gazebo picking
adapter, strictly namespaced under `/simulation/`; it does not provide a
physical robot interface.

## Environment

Install ROS 2 Jazzy and the declared ROS packages using rosdep for the target
operating system. Then create the isolated Python environment:

```bash
cd services/crystal-robotics
source /opt/ros/jazzy/setup.bash
rosdep install --from-paths . --ignore-src -r -y
uv venv --python 3.12 --system-site-packages
uv sync --frozen --group dev
uv run pytest
```

The ROS package is ament-python buildable with `colcon`; the lockfile covers the
numerical, image, and validation dependencies used by the standalone simulation
algorithms. The opt-in venv exposes ROS-installed Python modules through system
site packages. `rclpy` is supplied by ROS and is intentionally not a PyPI
dependency.

`crystal-robotics-localizer` consumes synchronized RGB8, depth, CameraInfo, and
Detection2DArray messages only under `/simulation/`. Give it the JSON
`calibration_snapshot` returned by the backend robotics configuration API via
the `calibration_json` ROS parameter. It publishes `PointStamped` positions
under `/simulation/`; it does not publish poses from boxes or command topics.

## Coordinate and calibration contract

- World coordinates are right-handed REP-103 coordinates in meters.
- Camera coordinates use the ROS optical frame: x right, y down, z forward.
- `world_T_camera` maps a point from the camera optical frame into the world frame.
- Intrinsics and 2D detector coordinates use calibrated original-image pixels.
- RGB is RGB8. Depth is explicitly decoded from `32FC1` meters or `16UC1`
  millimeters into meters; other encodings are rejected.
- Calibration snapshots carry the approved calibration ID/checksum and a
  checksum over the robotics intrinsics, extrinsics, and uncertainty.
- Localization reports a world-frame position and a covariance in m². Stale
  timestamps, unapproved/tampered calibration, invalid SE(3) matrices, and
  insufficient depth fail closed.

Object localization lifts a detector box center using RGB-D depth; it does not
infer orientation. Six-dimensional pose is limited to the fixed
`crystal_asymmetric_pyramid_v1` benchmark, using all six model-specific 2D/3D
keypoint correspondences with PnP. It reports translation in meters, a normalized
xyzw quaternion, and covariance ordered rotation-vector radians then translation
meters. `evaluate_pose` compares that output with known simulation truth. No pose
claim is made from a detection box alone.

The existing `DimensionalMeasurementProvider` remains a **planar measurement**
provider and is not represented as 3D localization or robot pose.

## Simulation picking

The picking profile is `ros_jazzy_gazebo_harmonic_moveit2`, using ROS 2 Jazzy,
Gazebo Harmonic, and MoveIt 2. The included launch starts the fixed
`panda_table_pick_v1` world, RGB-D topic and Gazebo pose-service bridges, and
the backend worker:

See the official [Gazebo Harmonic ROS 2 integration guide](https://gazebosim.org/docs/harmonic/ros2_integration/)
and the [Jazzy ros_gz_bridge interface reference](https://github.com/gazebosim/ros_gz/blob/jazzy/ros_gz_bridge/README.md)
for the supported bridge configuration and service types.

```bash
source /opt/ros/jazzy/setup.bash
source <compatible_moveit_workspace>/install/setup.bash
export CRYSTAL_ROBOTICS_API_BASE_URL=http://127.0.0.1:8000/api/v1
export CRYSTAL_ROBOTICS_API_TOKEN=<simulation-worker-token>
ros2 launch crystal_robotics picking_worker.launch.py
```

This is **not a complete Panda robot bringup**. Launch a compatible Panda
MoveIt 2/`ros2_control` simulation separately, with the expected
`/simulation/move_action`, `/simulation/execute_trajectory`,
`/simulation/panda_hand_controller/gripper_cmd`, and
`/simulation/apply_planning_scene` endpoints. The launch intentionally does
not start, discover, or connect to a physical robot. The Gazebo bridge maps
sensor timestamps to wall-clock time and assigns the calibrated
`camera_optical` frame; configure the approved calibration snapshot to match
the bundled scene camera's intrinsics and frame.

A detector must publish synchronized `vision_msgs/Detection2DArray` messages
on `/simulation/camera/detections`, with the six target landmarks identified
by class IDs `<target_label>/keypoint/<0..5>` and their image-space centers.
No detector or ground-truth keypoint publisher is bundled; missing or
duplicated keypoints fail closed as occlusion. The workflow randomizes the
target's table position and yaw from each request seed, plans and executes the
pick in simulation, then verifies object following from a new RGB-D frame.
Stale observations, uncertainty/reprojection limits, workspace bounds,
unreachable plans, controller/gripper failures, timeout, and cancellation
prevent a successful result.

Submit jobs from Crystal's **Simulation robotics** page. For a real seeded
benchmark, use the installed `crystal-robotics-pick-benchmark` command with a
configured robotics calibration ID and the same authenticated API environment:

```bash
crystal-robotics-pick-benchmark \
  --configuration-id <approved-robotics-configuration-id> \
  --runs 20 --seed-start 100 --output pick-benchmark.json
```

The report contains completed-run success rate, per-seed status, measured
workflow latency, and stack versions returned by successful simulation
results. It never marks timeouts as completed or fills absent results with
estimated metrics. `simulation/scenarios.yaml` names the required occlusion,
unreachable-plan, failed-grasp, stale-frame, and cancellation cases; those
scenarios and the seeded benchmark must be executed against the real ROS /
Gazebo / MoveIt stack before reporting measured outcomes.

The simulation workflow is not a certified safety controller. Any future
physical actuation requires a separate adapter and commissioning process;
simulation results do not establish real grasp reliability.

## Observation and feedback safeguards

Box localization now reports the RGB-D `frame_id`, explicit
`orientation_status=unavailable_from_box` and a null quaternion. It uses median
valid depth in the inner object region and includes robust depth spread in its
covariance. Nonzero camera distortion is rejected on this pinhole box path;
provide a rectified/aligned image and its matching calibration. The model-specific
PnP path retains distortion support and rejects degenerate keypoints, nonfinite
solutions, landmarks behind the camera and unobservable pose covariance.

RGB, depth and intrinsics must share the calibrated optical frame and fall within
the declared finite synchronization tolerance. Freshness uses the oldest contributing
observation. Both ROS nodes explicitly subscribe with sensor-data QoS, and detector
headers must match the camera frame and timestamp. Post-pick verification requests
TF at the observation timestamp and rejects a transform outside the synchronization
tolerance; it no longer combines the latest end-effector pose with an earlier image.

A pick needs successful controller feedback, a closed gripper and observed object
following. Invalid/nonfinite/negative following error fails the workflow before
sending invalid evidence to the backend. Unexpected adapter failures produce the
existing `simulation_unavailable` terminal error. Neither a box nor command dispatch
establishes orientation or pick success.

Focused validation uses the existing runtime and robotics environments:

```bash
services/crystal-runtime/.venv/bin/python -m pytest \
  services/crystal-runtime/tests/test_tracking.py \
  services/crystal-runtime/tests/test_step7_continuous.py \
  services/crystal-runtime/tests/test_task41_trigger_recipe.py -q
services/crystal-robotics/.venv/bin/python -m pytest \
  services/crystal-robotics/tests/test_localization.py \
  services/crystal-robotics/tests/test_picking.py \
  services/crystal-robotics/tests/test_benchmark.py -q
```

Gazebo is available in the development environment used for these changes, but
ROS 2 (`ros2`, `/opt/ros`) is absent. The Jazzy/MoveIt/ros_gz launch and correlated
inspect-localize-pick-feedback round trip have therefore not been run. In a prepared
ROS environment, use the existing `picking_worker.launch.py` command above, the
simulation token and MoveIt action/service endpoints, then the existing benchmark
runner. Verify both a successful pick and an intentional failure before advertising
that full workflow as operational. Unit port fixtures are not simulated robot feedback.
