from crystal_robotics.benchmark import summarize_runs


def test_benchmark_reports_scene_seed_success_and_completed_latency() -> None:
    report = summarize_runs(
        [
            {
                "id": "job-success",
                "status": "succeeded",
                "created_at": "2026-12-26T10:00:00+00:00",
                "completed_at": "2026-12-26T10:00:02+00:00",
                "input": {"simulation_seed": 11},
                "simulation_result": {
                    "duration_ms": 2000.0,
                    "stack_version": "ros_jazzy_gazebo_harmonic_moveit2",
                },
                "evidence": [],
            },
            {
                "id": "job-failed",
                "status": "failed",
                "created_at": "2026-12-26T10:00:00+00:00",
                "completed_at": "2026-12-26T10:00:03+00:00",
                "input": {"simulation_seed": 12},
                "evidence": [],
            },
            {
                "id": "job-pending",
                "status": "executing",
                "created_at": "2026-12-26T10:00:00+00:00",
                "completed_at": None,
                "input": {"simulation_seed": 13},
                "evidence": [],
            },
        ]
    )

    assert report["scene_id"] == "panda_table_pick_v1"
    assert report["stack_versions"] == ["ros_jazzy_gazebo_harmonic_moveit2"]
    assert report["success_rate"] == 0.5
    assert report["latency_median_ms"] == 2500.0
    assert report["latency_p95_ms"] == 3000.0
    assert [item["seed"] for item in report["runs"]] == [11, 12, 13]
    assert report["completed_runs"] == 2
    assert report["runs"][2]["status"] == "executing"
    assert report["runs"][2]["latency_ms"] is None
