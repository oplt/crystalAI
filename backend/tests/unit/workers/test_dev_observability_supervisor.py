from backend.core.dev_services import ALLOWED_SERVICES
from backend.workers.dev_observability_supervisor import DevObservabilitySupervisor


def test_observability_allowlist_is_hardcoded() -> None:
    assert frozenset({"prometheus", "tempo", "grafana"}) == ALLOWED_SERVICES


def test_supervisor_rejects_unknown_service() -> None:
    supervisor = DevObservabilitySupervisor()
    try:
        supervisor.status("postgres")
    except ValueError:
        return
    raise AssertionError("Unknown services must be rejected")


def test_grafana_starts_dependencies(monkeypatch) -> None:
    supervisor = DevObservabilitySupervisor()
    actions: list[tuple[str, tuple[str, ...]]] = []
    grafana_status = {"value": "stopped"}
    monkeypatch.setattr(
        supervisor,
        "_compose_status",
        lambda _service: grafana_status["value"],
    )
    monkeypatch.setattr(
        supervisor,
        "_compose_action",
        lambda action, services: (
            actions.append((action, services)),
            grafana_status.update(value="healthy"),
        ),
    )
    monkeypatch.setattr(supervisor, "_set_status", lambda _service, _status: None)

    assert supervisor.start("grafana") == "healthy"
    assert actions == [
        ("start", ("prometheus", "tempo")),
        ("start", ("grafana",)),
    ]


def test_stop_dependency_is_preserved_for_running_grafana(monkeypatch) -> None:
    supervisor = DevObservabilitySupervisor()
    stopped: list[tuple[str, tuple[str, ...]]] = []
    monkeypatch.setattr(
        supervisor,
        "_compose_status",
        lambda _service: "healthy",
    )
    monkeypatch.setattr(
        supervisor,
        "_compose_action",
        lambda action, services: stopped.append((action, services)),
    )
    monkeypatch.setattr(supervisor, "_set_status", lambda _service, _status: None)

    assert supervisor.stop("prometheus") == "healthy"
    assert stopped == []


def test_observability_supervisor_rejects_arbitrary_container(monkeypatch) -> None:
    supervisor = DevObservabilitySupervisor()
    monkeypatch.setattr(supervisor, "_compose_status", lambda _service: "stopped")

    try:
        supervisor.start("postgres")
    except ValueError:
        return
    raise AssertionError("Arbitrary containers must be rejected")
