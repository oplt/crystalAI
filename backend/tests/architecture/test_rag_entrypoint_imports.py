"""Smoke-test retained canonical entry points.

The former RAG benchmark and evaluation modules were removed with the RAG
product slice. They are intentionally not restored; the retained application,
worker, and deterministic benchmark entry points remain covered here.
"""

import importlib

import pytest


@pytest.mark.parametrize(
    "module_name",
    (
        "backend.api.main",
        "backend.workers.run_worker",
        "backend.workers.tasks",
        "backend.tests.benchmarks.test_quality_benchmarks",
    ),
)
def test_retained_entrypoint_modules_import_from_canonical_paths(module_name: str) -> None:
    importlib.import_module(module_name)
