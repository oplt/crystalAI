from backend.core.config import settings
from backend.workers.dev_worker_supervisor import (
    PROFILE_QUEUES,
    DevWorkerSupervisor,
    profile_for_queue,
)


def test_all_supported_profiles_have_allowlisted_queues() -> None:
    assert set(PROFILE_QUEUES) == {
        "general",
        "maintenance",
        "ai-batch",
        "crystal-inference",
    }


def test_profiles_use_existing_queue_configuration() -> None:
    assert PROFILE_QUEUES["crystal-inference"] == ("CELERY_CRYSTAL_INFERENCE_QUEUE",)
    assert PROFILE_QUEUES["maintenance"] == ("CELERY_MAINTENANCE_QUEUE",)
    assert profile_for_queue(settings.CELERY_CRYSTAL_INFERENCE_QUEUE) == "crystal-inference"
    assert profile_for_queue(settings.CELERY_AI_BATCH_QUEUE) == "ai-batch"


def test_supervisor_unit_name_is_checkout_specific() -> None:
    supervisor = DevWorkerSupervisor()
    unit = supervisor._unit_name("crystal-inference")
    assert unit.startswith("crystalai-dev-worker-")
    assert unit.endswith("-crystal-inference.service")


def test_simultaneous_starts_use_single_profile_lock(monkeypatch) -> None:
    first = DevWorkerSupervisor()
    second = DevWorkerSupervisor()
    held = {"held": False}

    def lock(_profile: str) -> bool:
        if held["held"]:
            return False
        held["held"] = True
        return True

    monkeypatch.setattr(first, "_lock", lock)
    monkeypatch.setattr(second, "_lock", lock)
    monkeypatch.setattr(first, "_unit_active", lambda _profile: False)
    monkeypatch.setattr(second, "_unit_active", lambda _profile: False)
    monkeypatch.setattr(first, "_worker_ready", lambda _profile: True)
    monkeypatch.setattr(second, "_worker_ready", lambda _profile: True)
    monkeypatch.setattr(
        "backend.workers.dev_worker_supervisor.subprocess.run",
        lambda *_args, **_kwargs: type("Result", (), {"returncode": 0})(),
    )

    assert first.start("crystal-inference") is True
    assert second.start("crystal-inference") is False


def test_idle_worker_stops_only_after_configured_timeout(monkeypatch) -> None:
    supervisor = DevWorkerSupervisor()
    supervisor.running.add("crystal-inference")
    supervisor.started_at["crystal-inference"] = 0.0
    supervisor.last_busy["crystal-inference"] = 0.0
    monkeypatch.setattr(supervisor, "_worker_ready", lambda _profile: True)
    monkeypatch.setattr(supervisor, "_worker_busy", lambda _profile: False)
    monkeypatch.setattr(supervisor, "_queue_busy", lambda _profile: False)
    monkeypatch.setattr(supervisor, "_unit_name", lambda _profile: "test.service")
    monkeypatch.setattr(supervisor, "_unlock", lambda _profile: None)
    monkeypatch.setattr("backend.workers.dev_worker_supervisor.time.monotonic", lambda: 299.0)
    monkeypatch.setattr(
        "backend.workers.dev_worker_supervisor.subprocess.run",
        lambda *_args, **_kwargs: type("Result", (), {"returncode": 0})(),
    )
    monkeypatch.setattr(
        "backend.workers.dev_worker_supervisor.shutil.which",
        lambda name: f"/usr/bin/{name}",
    )

    assert supervisor.stop_if_idle("crystal-inference") is False


def test_active_worker_is_never_stopped(monkeypatch) -> None:
    supervisor = DevWorkerSupervisor()
    supervisor.running.add("crystal-inference")
    supervisor.started_at["crystal-inference"] = 0.0
    monkeypatch.setattr(supervisor, "_worker_ready", lambda _profile: True)
    monkeypatch.setattr(supervisor, "_worker_busy", lambda _profile: True)
    monkeypatch.setattr(supervisor, "_queue_busy", lambda _profile: False)

    assert supervisor.stop_if_idle("crystal-inference") is False
    assert "crystal-inference" in supervisor.running


def test_reconcile_restores_worker_when_queue_is_queued(monkeypatch) -> None:
    supervisor = DevWorkerSupervisor()
    started: list[str] = []
    monkeypatch.setattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    monkeypatch.setattr(supervisor, "_queue_busy", lambda profile: profile == "crystal-inference")
    monkeypatch.setattr(supervisor, "start", lambda profile: started.append(profile) or True)

    supervisor.reconcile()

    assert "crystal-inference" in started


def test_stop_if_idle_handles_worker_adopted_without_start_timestamp(monkeypatch) -> None:
    # A supervisor restart adopts already-running systemd workers via
    # _unit_active(); those profiles have no started_at/last_busy entries.
    supervisor = DevWorkerSupervisor()
    supervisor.running.add("ai-batch")
    monkeypatch.setattr(supervisor, "_worker_ready", lambda _profile: True)
    monkeypatch.setattr(supervisor, "_worker_busy", lambda _profile: True)
    monkeypatch.setattr(supervisor, "_queue_busy", lambda _profile: False)

    assert supervisor.stop_if_idle("ai-batch") is False
    assert "ai-batch" in supervisor.running
