#!/usr/bin/env bash
# Independent, continue-on-failure quality gate. Run: bash scripts/check-all.sh
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 2
ART="$ROOT/.audit-artifacts/$(date +%Y%m%d-%H%M%S)-$$"
mkdir -p "$ART/logs"
PY="$ROOT/backend/.venv/bin/python"
BIN="$ROOT/backend/.venv/bin"
NPM="$ROOT/frontend/node_modules/.bin"
RESULTS="$ART/results.tsv"
printf 'category\tname\tstatus\tseconds\tlog\n' > "$RESULTS"
failures=0; skips=0; passes=0

# Every independent check runs, even if an earlier check failed.
run() {
  local category="$1" name="$2"; shift 2
  local slug="${category}-${name}" start=$SECONDS rc status
  slug="${slug//[^a-zA-Z0-9_-]/_}"
  local logfile="$ART/logs/$slug.log"
  printf '\n===== [%s] %s =====\n' "$category" "$name"
  "$@" >"$logfile" 2>&1; rc=$?
  if (( rc == 0 )); then status=PASS; ((passes+=1)); else status=FAIL; ((failures+=1)); fi
  printf '%s: %s (%ss) -> %s\n' "$status" "$name" "$((SECONDS-start))" "$logfile"
  if (( rc != 0 )); then tail -n 25 "$logfile"; fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$category" "$name" "$status" "$((SECONDS-start))" "$logfile" >> "$RESULTS"
  return 0
}
skip() {
  local category="$1" name="$2" reason="$3"
  printf 'SKIP [%s] %s: %s\n' "$category" "$name" "$reason"
  printf '%s\t%s\tSKIP\t0\t%s\n' "$category" "$name" "$reason" >> "$RESULTS"
  ((skips+=1))
}
run_bin() {
  local category="$1" name="$2" executable="$3"; shift 3
  if [[ -x "$executable" ]]; then run "$category" "$name" "$executable" "$@";
  else skip "$category" "$name" "Missing executable $executable"; fi
}
run_npm() {
  local category="$1" name="$2" script="$3"
  if [[ ! -d frontend/node_modules ]]; then skip "$category" "$name" 'npm dependencies not installed'; return; fi
  if (cd frontend && node -e '
    const scripts = require("./package.json").scripts || {};
    process.exit(Object.prototype.hasOwnProperty.call(scripts, process.argv[1]) ? 0 : 1);
  ' "$script"); then
    run "$category" "$name" bash -c 'cd frontend && CI=true npm run "$1"' _ "$script"
  else
    skip "$category" "$name" "No frontend npm script: $script"
  fi
}

# 1. Static code quality
run_bin backend ruff-lint "$BIN/ruff" check backend
run_bin backend ruff-format "$BIN/ruff" format --check backend
if [[ -x "$BIN/pyright" ]]; then run backend pyright bash -c 'cd backend && "$1" -p pyproject.toml' _ "$BIN/pyright"; else skip backend pyright 'pyright missing'; fi
if [[ -x "$BIN/vulture" ]]; then run backend vulture bash -c 'cd backend && "$1" --min-confidence 100' _ "$BIN/vulture"; else skip backend vulture 'vulture missing'; fi
if command -v uv >/dev/null && [[ -x "$PY" ]]; then
  run backend dependency-consistency uv pip check --python "$PY"
  run backend lock-consistency bash -c 'cd backend && uv lock --check'
else skip backend dependency-consistency 'uv or backend venv missing'; skip backend lock-consistency 'uv or backend venv missing'; fi
for spec in 'lint:eslint' 'format:check:prettier' 'typecheck:typescript' 'knip:unused-code' 'knip:production:unused-production-code'; do
  IFS=: read -r script part extra <<< "$spec"
  if [[ -n "${extra:-}" ]]; then script="$script:$part"; name="$extra"; else name="$part"; fi
  run_npm frontend "$name" "$script"
done

# 2. Architecture, boundaries, and API contracts
run_bin architecture backend-import-boundaries "$BIN/lint-imports" --config .importlinter --no-cache
for spec in 'architecture:test:frontend-boundary-tests' 'architecture:check:frontend-dependency-rules' 'api:check:frontend-api-contract'; do
  IFS=: read -r a b name <<< "$spec"
  run_npm architecture "$name" "$a:$b"
done
if [[ -x "$NPM/depcruise" ]]; then
  if [[ -f frontend/.dependency-cruiser.cjs ]]; then
    run architecture dependency-cruiser bash -c 'cd frontend && ./node_modules/.bin/depcruise --config .dependency-cruiser.cjs src'
  elif [[ -f frontend/.dependency-cruiser.js ]]; then
    run architecture dependency-cruiser bash -c 'cd frontend && ./node_modules/.bin/depcruise --config .dependency-cruiser.js src'
  else skip architecture dependency-cruiser 'No dependency-cruiser config'; fi
else skip architecture dependency-cruiser 'dependency-cruiser not installed'; fi
if [[ -f scripts/check_architecture.py && -x "$PY" ]]; then
  run architecture backend-policy "$PY" scripts/check_architecture.py
else skip architecture backend-policy 'No scripts/check_architecture.py; import-linter may cover this'; fi
if [[ -f scripts/check_openapi_contract.py && -x "$PY" ]]; then
  run architecture openapi-contract "$PY" scripts/check_openapi_contract.py
else skip architecture openapi-contract 'No dedicated OpenAPI contract checker; provide baseline and checker'; fi

# 3. Security and deployment configuration
if command -v npm >/dev/null && [[ -d frontend/node_modules ]]; then
  run security npm-audit bash -c 'cd frontend && npm audit --audit-level=high'
else skip security npm-audit 'npm dependencies missing'; fi
if [[ -x "$BIN/pip-audit" ]]; then run security pip-audit "$BIN/pip-audit"; else skip security pip-audit 'pip-audit not installed'; fi
if [[ -x "$BIN/bandit" ]]; then run security bandit "$BIN/bandit" -q -r backend -x backend/tests; else skip security bandit 'bandit not installed'; fi
if command -v gitleaks >/dev/null; then run security gitleaks gitleaks detect --source . --no-git --redact; else skip security gitleaks 'gitleaks not installed'; fi
if command -v docker >/dev/null && [[ -f infra/docker-compose.yml ]]; then
  if [[ -f infra/.env ]]; then
    run security compose-config docker compose --env-file infra/.env --project-directory . -f infra/docker-compose.yml --profile "*" config --quiet
  else
    run security compose-config env MINIO_ROOT_USER=crystalaiMinio MINIO_ROOT_PASSWORD=ephemeral_test_only docker compose --project-directory . -f infra/docker-compose.yml --profile "*" config --quiet
  fi
else skip security compose-config 'Docker or compose file missing'; fi
if command -v trivy >/dev/null; then run security trivy-filesystem trivy fs --scanners vuln,misconfig --exit-code 1 --severity HIGH,CRITICAL .; else skip security trivy-filesystem 'trivy not installed'; fi

# 4. Backend integration tests on disposable databases, then frontend tests.
# Infrastructure setup is isolated so static checks continue even when Docker fails.
pg=''; redis=''
cleanup() {
  [[ -z "$pg" ]] || docker rm -f "$pg" >/dev/null 2>&1 || true
  [[ -z "$redis" ]] || docker rm -f "$redis" >/dev/null 2>&1 || true
}
trap cleanup EXIT
setup_test_services() {
  command -v docker >/dev/null && docker info >/dev/null 2>&1 || return 1
  pg="$(docker run -d --rm -e POSTGRES_USER=crystalai_test -e POSTGRES_PASSWORD=ephemeral_test_only -e POSTGRES_DB=crystalai_test -p 127.0.0.1::5432 pgvector/pgvector:pg18)" || return 1
  redis="$(docker run -d --rm -p 127.0.0.1::6379 redis:7-alpine)" || return 1
  local i
  for ((i=0;i<90;i++)); do
    if docker exec "$pg" pg_isready -U crystalai_test -d crystalai_test >/dev/null 2>&1 &&
       [[ "$(docker exec "$redis" redis-cli ping 2>/dev/null)" == PONG ]]; then return 0; fi
    sleep 1
  done
  return 1
}
if [[ -x "$PY" ]] && command -v docker >/dev/null; then
  run integration disposable-services setup_test_services
  if [[ -n "$pg" && -n "$redis" ]] && docker exec "$pg" pg_isready -U crystalai_test -d crystalai_test >/dev/null 2>&1; then
    pg_port="$(docker port "$pg" 5432/tcp | awk -F: 'NR==1 {print $NF}')"
    redis_port="$(docker port "$redis" 6379/tcp | awk -F: 'NR==1 {print $NF}')"
    export APP_ENV=test DATABASE_URL="postgresql+asyncpg://crystalai_test:ephemeral_test_only@127.0.0.1:$pg_port/crystalai_test"
    export REDIS_URL="redis://127.0.0.1:$redis_port/0" CELERY_TASK_ALWAYS_EAGER=true
    export CELERY_BROKER_URL="$REDIS_URL" CELERY_RESULT_BACKEND="$REDIS_URL"
    export JWT_SECRET="$("$PY" -c 'import secrets; print(secrets.token_urlsafe(48))')"
    export JWT_ALGORITHM=HS256 ACCESS_TOKEN_EXPIRE_MINUTES=15 REFRESH_TOKEN_EXPIRE_DAYS=7
    export LOG_TO_FILE=false AI_ENABLED=false RAG_ENABLED=false MEMORY_ENABLED=false
    export OBSERVABILITY_ENABLED=false AI_MCP_ENABLED=false INTEGRATIONS_ENABLED=false
    export ANALYTICS_ENABLED=false ANALYTICS_POSTHOG_ENABLED=false AI_DEFAULT_PROVIDER=local AI_EMBEDDING_PROVIDER=local
    unset STORAGE_BUCKET SMTP_HOST SENTRY_DSN OPENAI_API_KEY ANTHROPIC_API_KEY
    run integration alembic-upgrade bash -c 'cd backend && PYTHONPATH="$1" "$2" -m alembic upgrade head' _ "$ROOT" "$PY"
    run integration alembic-schema-drift bash -c 'cd backend && PYTHONPATH="$1" "$2" -m alembic check' _ "$ROOT" "$PY"
    run backend pytest bash -c 'PYTHONPATH="$1" "$2" -m pytest -c backend/pyproject.toml backend/tests --junitxml="$3/backend-junit.xml"' _ "$ROOT" "$PY" "$ART"
  else
    skip integration alembic-upgrade 'Disposable database unavailable'
    skip integration alembic-schema-drift 'Disposable database unavailable'
    skip backend pytest 'Disposable database unavailable'
  fi
else skip integration disposable-services 'Docker or Python environment missing'; skip backend pytest 'Docker or Python environment missing'; fi
cleanup; pg=''; redis=''
run_npm frontend component-tests test:coverage
run_npm frontend production-build build
run_npm architecture pwa pwa:check
run_npm architecture frontend-performance perf:check
# Optional browser tests require a separately managed running test stack.
if [[ "${RUN_E2E:-0}" == 1 && -x "$NPM/playwright" ]]; then
  run frontend playwright bash -c 'cd frontend && ./node_modules/.bin/playwright test --reporter=line'
else skip frontend playwright 'Set RUN_E2E=1 and provide test application URLs'; fi

# 5. Machine-readable summary. Do not mask failures with the report generator.
if [[ -x "$PY" ]]; then
  "$PY" - "$RESULTS" "$ART/summary.json" <<'PYCODE' || true
import csv, json, sys
from collections import Counter
with open(sys.argv[1], newline='') as f:
    rows = list(csv.DictReader(f, delimiter='\t'))
counts = Counter(r['status'] for r in rows)
with open(sys.argv[2], 'w') as f:
    json.dump({'totals': dict(counts), 'checks': rows}, f, indent=2)
PYCODE
fi
printf '\n===== FINAL SUMMARY =====\nPASS=%d FAIL=%d SKIP=%d\nResults: %s\n' "$passes" "$failures" "$skips" "$ART"
column -t -s $'\t' "$RESULTS" 2>/dev/null || cat "$RESULTS"
if (( failures > 0 )); then exit 1; fi
if (( skips > 0 )); then echo 'WARNING: Some checks were skipped; this is not a complete release gate.'; exit 2; fi
exit 0
