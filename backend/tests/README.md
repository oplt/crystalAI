# Backend test architecture

Tests are organized by execution requirement first and domain second:

- `unit/` contains isolated in-process tests.
- `integration/` contains tests that require PostgreSQL, Redis, workers or other real adapters.
- `security/`, `contracts/` and `architecture/` are mandatory quality boundaries that complement both levels.
- `migrations/`, `benchmarks/` and `evaluations/` are explicit release or scheduled cohorts.
- Shared fixtures, factories and fakes live in `fixtures/`, `factories/` and `fakes/`.

Pytest discovery and marker definitions are centralized in `backend/pyproject.toml`. Fixtures are loaded as plugins but provision resources only when requested by a test.

## Retained product scope

The API composition tests cover the retained identity, Crystal, MCP, integrations, observability, settings, and admin routes. The general project, AI, RAG, calendar, and memory slices were intentionally removed; their old routes and RAG benchmark/evaluation entry points are not restored to satisfy stale tests. The RAG-named architecture module now smoke-tests retained application, worker, and benchmark entry points instead.

Useful local commands:

```bash
cd backend
uv run pytest tests/unit
uv run pytest tests/contracts tests/architecture
uv run pytest tests/integration
```
