"""Constants for the local development observability service manager."""

ALLOWED_SERVICES = frozenset({"prometheus", "tempo", "grafana"})
COMMAND_CHANNEL = "crystalai:dev:observability-command"
STATUS_PREFIX = "crystalai:dev:observability:"
WORKER_COMMAND_CHANNEL = "crystalai:dev:worker-command"
