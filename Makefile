.DEFAULT_GOAL := help
SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.NOTPARALLEL:

VENV ?= $(CURDIR)/backend/.venv
PYTHON := $(abspath $(VENV))/bin/python
BIN := $(abspath $(VENV))/bin
BACKEND_PORT ?= 8000
FRONTEND_PORT ?= 5174
MINIO_API_PORT ?= 9000
DEV_OPEN ?= 1
BACKEND_RELOAD ?= 1
DEV_STOP_TIMEOUT ?= 30
DEV_STACK_MODE ?= lightweight
DEV_WORKER_MODE ?= isolated
COMPOSE_FILE ?= infra/docker-compose.yml
COMPOSE = docker compose --project-directory . -f "$(COMPOSE_FILE)" $(if $(wildcard infra/.env),--env-file infra/.env)
UV_PROJECT_ENVIRONMENT := $(abspath $(VENV))
export UV_PROJECT_ENVIRONMENT
override export PYTHONOPTIMIZE := 0
export BACKEND_PORT FRONTEND_PORT DEV_OPEN BACKEND_RELOAD DEV_STACK_MODE DEV_WORKER_MODE PYTHON

# The unit is unique per checkout, so different checkouts do not share a service.
DEV_UNIT := crystalai-dev-$(shell printf '%s' '$(CURDIR)' | sha256sum | cut -c1-24).service

.PHONY: help setup install dev dev-full dev-workers dev-stop dev-status dev-logs \
        dev-ports-kill infra db _dev-service _dev-prereqs

help: ## Show supported commands
	@awk 'BEGIN {FS=":.*## "} /^[a-zA-Z][a-zA-Z0-9-]*:.*## / {printf "%-20s %s\n", $$1, $$2}' $(firstword $(MAKEFILE_LIST))

setup: ## Create missing local environment files and install dependencies
	@for d in backend frontend infra; do \
	  if [[ -f "$$d/.env.example" && ! -e "$$d/.env" ]]; then \
	    (umask 077; cp "$$d/.env.example" "$$d/.env"); \
	    echo "Created $$d/.env (review before running)"; \
	  fi; \
	done
	+$(MAKE) install

install: ## Install locked backend and frontend dependencies
	@command -v uv >/dev/null && command -v npm >/dev/null
	cd backend && uv sync --locked --all-extras
	cd frontend && npm ci
	@if [[ -f services/crystal-runtime/uv.lock ]]; then \
	  cd services/crystal-runtime && UV_PROJECT_ENVIRONMENT="$(CURDIR)/services/crystal-runtime/.venv" uv sync --locked --no-dev --extra cpu; \
	fi

_dev-prereqs:
	@for cmd in systemctl systemd-run journalctl flock fuser ss docker curl; do \
	  command -v "$$cmd" >/dev/null || { echo "Missing command: $$cmd" >&2; exit 2; }; \
	done
	@systemctl --user show-environment >/dev/null || { echo 'A systemd user manager is required' >&2; exit 2; }
	@test -x "$(PYTHON)" && test -x "$(BIN)/honcho" || { echo 'Run make install' >&2; exit 2; }
	@test -x frontend/node_modules/.bin/vite || { echo 'Run make install' >&2; exit 2; }
	@"$(PYTHON)" -c 'from backend.core.config import settings; assert settings.APP_ENV.lower() in {"dev", "development", "local"}, "Refusing to start outside development"'
	@[[ "$(BACKEND_PORT)" =~ ^[1-9][0-9]{0,4}$$ && "$(FRONTEND_PORT)" =~ ^[1-9][0-9]{0,4}$$ ]] && \
	  (( $(BACKEND_PORT) <= 65535 && $(FRONTEND_PORT) <= 65535 )) && \
	  [[ "$(BACKEND_PORT)" != "$(FRONTEND_PORT)" ]] || { echo 'Invalid or duplicate ports' >&2; exit 2; }

# Intentionally aggressive: LOCAL DEVELOPMENT ONLY. Never include DB/Redis ports.
# Kill only listeners on the two configured application ports, then wait for release.
# fuser may not identify processes owned by another user; fail rather than proceed.
define reclaim_ports
for port in $(BACKEND_PORT) $(FRONTEND_PORT); do \
  echo "Reclaiming local TCP port $$port"; \
  pids=$$(fuser -n tcp "$$port" 2>/dev/null || true); \
  if [[ -n "$$pids" ]]; then \
    ps -o pid,user,args -p $$(echo "$$pids" | xargs | tr ' ' ',') || true; \
    fuser -k -TERM -n tcp "$$port" >/dev/null 2>&1 || true; \
  fi; \
done; \
for attempt in $$(seq 1 30); do \
  busy=0; \
  for port in $(BACKEND_PORT) $(FRONTEND_PORT); do \
    if ss -H -ltn "( sport = :$$port )" | grep -q .; then busy=1; fi; \
  done; \
  if (( busy == 0 )); then echo 'Application ports released'; break; fi; \
  if (( attempt == 10 )); then \
    echo 'Escalating to SIGKILL for lingering local port owners'; \
    for port in $(BACKEND_PORT) $(FRONTEND_PORT); do fuser -k -KILL -n tcp "$$port" >/dev/null 2>&1 || true; done; \
  fi; \
  if (( attempt == 30 )); then \
    echo 'ERROR: Application ports still occupied:' >&2; \
    ss -ltnp | grep -E ':($(BACKEND_PORT)|$(FRONTEND_PORT))\b' >&2 || true; exit 1; \
  fi; \
  sleep 0.3; \
done
endef

dev-ports-kill: ## Force-release the two configured local application ports
	@$(reclaim_ports)

dev-stop: ## Stop managed application processes; preserve Docker data
	@command -v systemctl >/dev/null
	@if systemctl --user is-active --quiet "$(DEV_UNIT)"; then \
	  systemctl --user stop "$(DEV_UNIT)"; \
	fi
	@echo 'Development service stopped'

dev-status: ## Show managed development session
	@systemctl --user status --no-pager "$(DEV_UNIT)" || true

dev-logs: ## Follow development logs
	@journalctl --user -u "$(DEV_UNIT)" -n 100 -f --no-pager

# A lock prevents two concurrent make dev invocations from racing each other.
# Stop the old cgroup BEFORE killing ports, then launch the new cgroup.
define launch_dev
mkdir -p .runtime; \
exec 9>.runtime/lifecycle.lock; \
flock -n 9 || { echo 'Another development operation is running' >&2; exit 73; }; \
if systemctl --user is-active --quiet "$(DEV_UNIT)"; then systemctl --user stop "$(DEV_UNIT)"; fi; \
$(reclaim_ports); \
systemd-run --user --unit="$(DEV_UNIT)" --collect --service-type=exec \
  --working-directory="$(CURDIR)" \
  --property=KillMode=control-group \
  --property=TimeoutStopSec="$(DEV_STOP_TIMEOUT)" \
  --property=SendSIGKILL=yes \
  --setenv=PATH="$$PATH" \
  --setenv=BACKEND_PORT="$(BACKEND_PORT)" \
  --setenv=FRONTEND_PORT="$(FRONTEND_PORT)" \
  --setenv=DEV_OPEN="$(DEV_OPEN)" \
  --setenv=BACKEND_RELOAD="$(BACKEND_RELOAD)" \
  --setenv=DEV_STACK_MODE="$(1)" \
  --setenv=DEV_WORKER_MODE="$(DEV_WORKER_MODE)" \
  --setenv=UV_PROJECT_ENVIRONMENT="$(UV_PROJECT_ENVIRONMENT)" \
  -- "$(MAKE)" --no-print-directory -f "$(CURDIR)/Makefile" _dev-service \
    VENV="$(VENV)" COMPOSE_FILE="$(COMPOSE_FILE)" MINIO_API_PORT="$(MINIO_API_PORT)"; \
invocation=$$(systemctl --user show -p InvocationID --value "$(DEV_UNIT)"); \
flock -u 9; exec 9>&-; \
echo 'Development session started. Ctrl+C stops this session.'; \
cleanup() { \
  current=$$(systemctl --user show -p InvocationID --value "$(DEV_UNIT)" 2>/dev/null || true); \
  if [[ "$$current" == "$$invocation" ]]; then systemctl --user stop "$(DEV_UNIT)" || true; fi; \
}; \
trap cleanup EXIT; trap 'exit 130' INT; trap 'exit 143' TERM; \
journalctl --user -u "$(DEV_UNIT)" "_SYSTEMD_INVOCATION_ID=$$invocation" -n all -f --no-pager -o cat & \
log_pid=$$!; \
while [[ "$$(systemctl --user show -p InvocationID --value "$(DEV_UNIT)" 2>/dev/null || true)" == "$$invocation" ]] && \
      systemctl --user is-active --quiet "$(DEV_UNIT)"; do sleep 1; done; \
kill "$$log_pid" 2>/dev/null || true; wait "$$log_pid" 2>/dev/null || true; \
echo 'Development session ended; see make dev-logs'
endef

dev: _dev-prereqs ## Restart local backend, frontend and lightweight worker supervisors; reclaim ports
	@$(call launch_dev,lightweight)

dev-workers: _dev-prereqs ## Restart with dedicated Celery workers and Beat
	@$(call launch_dev,workers)

dev-full: _dev-prereqs ## Restart with Celery workers, Beat and observability
	@$(call launch_dev,full)

_dev-service:
	$(COMPOSE) up -d --wait --wait-timeout 90 postgres redis
	@"$(PYTHON)" -c 'from backend.core.config import settings; from redis import Redis; r=Redis.from_url(str(settings.REDIS_URL),socket_connect_timeout=5); assert r.ping(); r.close()'
	@if "$(PYTHON)" -c 'import sys; from urllib.parse import urlsplit; from backend.core.config import settings; u=urlsplit(settings.STORAGE_ENDPOINT_URL); sys.exit(0 if settings.STORAGE_PROVIDER == "s3" and settings.STORAGE_REQUIRED and settings.STORAGE_BUCKET and u.hostname in {"127.0.0.1", "localhost", "::1"} and u.port == int(sys.argv[1]) else 1)' "$(MINIO_API_PORT)"; then \
	  $(COMPOSE) --profile storage up -d --wait minio; \
	fi
	@case "$(DEV_STACK_MODE)" in \
	  lightweight) $(COMPOSE) stop prometheus tempo grafana >/dev/null 2>&1 || true; \
	    exec "$(BIN)/honcho" -e /dev/null -f Procfile.dev start backend frontend worker-supervisor observability-supervisor ;; \
	  workers|full) \
	    if [[ "$(DEV_STACK_MODE)" == full ]]; then $(COMPOSE) up -d --wait prometheus tempo grafana; \
	    else $(COMPOSE) stop prometheus tempo grafana >/dev/null 2>&1 || true; fi; \
	    case "$(DEV_WORKER_MODE)" in \
	      isolated) workers='worker-general worker-maintenance worker-crystal-inference worker-ai-batch' ;; \
	      shared) workers='worker' ;; \
	      *) echo 'DEV_WORKER_MODE must be isolated or shared' >&2; exit 2 ;; \
	    esac; \
	    exec "$(BIN)/honcho" -e /dev/null -f Procfile.dev start backend frontend $$workers beat ;; \
	  *) echo 'Invalid DEV_STACK_MODE' >&2; exit 2 ;; \
	esac

infra: ## ACTION=up|down|status|logs (Docker volumes preserved)
	@case "$${ACTION:-status}" in \
	  up) $(COMPOSE) up -d --wait ;; \
	  down) $(COMPOSE) down ;; \
	  status) $(COMPOSE) ps ;; \
	  logs) $(COMPOSE) logs --follow --tail=100 ;; \
	  *) echo 'ACTION=up|down|status|logs' >&2; exit 2 ;; \
	esac

db: ## Apply local database migrations (MIGRATE_CONFIRM=1 required)
	@[[ "$${MIGRATE_CONFIRM:-0}" == 1 ]] || { echo 'Set MIGRATE_CONFIRM=1' >&2; exit 2; }
	@"$(PYTHON)" -c 'from backend.core.config import settings; from urllib.parse import urlsplit; u=urlsplit(str(settings.DATABASE_URL)); assert settings.APP_ENV.lower() in {"dev","development","local"} and u.hostname in {"localhost","127.0.0.1","::1"}, "Refusing non-local migration"'
	@cd backend && PYTHONPATH="$(CURDIR)" "$(PYTHON)" -m alembic upgrade head
