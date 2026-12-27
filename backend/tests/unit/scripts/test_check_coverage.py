"""Regression tests for the coverage XML gate policy and parser."""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path

import pytest

VALID_ATTRIBUTES = {
    "line-rate": "0.80",
    "branch-rate": "0.80",
    "lines-covered": "80",
    "lines-valid": "100",
    "branches-covered": "40",
    "branches-valid": "50",
}


@pytest.fixture
def coverage():
    if importlib.util.find_spec("backend.scripts.check_coverage") is None:
        pytest.fail("backend.scripts.check_coverage is missing")
    return importlib.import_module("backend.scripts.check_coverage")


def write_report(tmp_path: Path, attributes: dict[str, str], *, tag: str = "coverage") -> Path:
    body = " ".join(f'{key}="{value}"' for key, value in attributes.items())
    path = tmp_path / "coverage.xml"
    path.write_text(f"<{tag} {body}></{tag}>", encoding="utf-8")
    return path


def test_valid_report_passes(tmp_path: Path, coverage) -> None:
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    assert coverage.main([str(path)]) == coverage.SUCCESS


def test_statement_floor_failure(tmp_path: Path, coverage) -> None:
    attributes = {**VALID_ATTRIBUTES, "line-rate": "0.40", "lines-covered": "40"}
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.POLICY_FAILURE


def test_branch_floor_is_staged_and_enforced_on_opt_in(tmp_path: Path, coverage) -> None:
    attributes = {**VALID_ATTRIBUTES, "branch-rate": "0.50", "branches-covered": "25"}
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.SUCCESS
    assert coverage.main([str(path), "--branch-fail-under", "0.8"]) == coverage.POLICY_FAILURE


def test_branch_floor_passes_when_met(tmp_path: Path, coverage) -> None:
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    assert coverage.main([str(path), "--branch-fail-under", "0.8"]) == coverage.SUCCESS


@pytest.mark.parametrize("missing", ["branch-rate", "branches-covered", "branches-valid"])
def test_missing_branch_measurement_is_invalid(tmp_path: Path, coverage, missing: str) -> None:
    attributes = {key: value for key, value in VALID_ATTRIBUTES.items() if key != missing}
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_zero_executable_branches_is_invalid(tmp_path: Path, coverage) -> None:
    attributes = {
        **VALID_ATTRIBUTES,
        "branch-rate": "0",
        "branches-covered": "0",
        "branches-valid": "0",
    }
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_zero_executable_lines_is_invalid(tmp_path: Path, coverage) -> None:
    attributes = {
        **VALID_ATTRIBUTES,
        "line-rate": "0",
        "lines-covered": "0",
        "lines-valid": "0",
    }
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


@pytest.mark.parametrize("value", ["nan", "inf", "-0.1", "1.1", "not-a-number"])
def test_invalid_rates_are_rejected(tmp_path: Path, coverage, value: str) -> None:
    attributes = {**VALID_ATTRIBUTES, "line-rate": value}
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_counts_above_valid_are_rejected(tmp_path: Path, coverage) -> None:
    attributes = {**VALID_ATTRIBUTES, "lines-covered": "101"}
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_inconsistent_rate_and_counts_are_rejected(tmp_path: Path, coverage) -> None:
    attributes = {**VALID_ATTRIBUTES, "line-rate": "0.99"}
    path = write_report(tmp_path, attributes)
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_unexpected_root_is_rejected(tmp_path: Path, coverage) -> None:
    path = write_report(tmp_path, VALID_ATTRIBUTES, tag="not-coverage")
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_malformed_xml_is_rejected(tmp_path: Path, coverage) -> None:
    path = tmp_path / "coverage.xml"
    path.write_text("<coverage line-rate='0.8'", encoding="utf-8")
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_entity_declaration_is_rejected(tmp_path: Path, coverage) -> None:
    body = " ".join(f'{key}="{value}"' for key, value in VALID_ATTRIBUTES.items())
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<?xml version="1.0"?><!DOCTYPE coverage [<!ENTITY boom "x">]>'
        f"<coverage {body}>&boom;</coverage>",
        encoding="utf-8",
    )
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_external_dtd_is_rejected(tmp_path: Path, coverage) -> None:
    body = " ".join(f'{key}="{value}"' for key, value in VALID_ATTRIBUTES.items())
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<?xml version="1.0"?><!DOCTYPE coverage SYSTEM "http://example.invalid/coverage.dtd">'
        f"<coverage {body}></coverage>",
        encoding="utf-8",
    )
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_empty_report_is_rejected(tmp_path: Path, coverage) -> None:
    path = tmp_path / "coverage.xml"
    path.write_text("", encoding="utf-8")
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


def test_missing_report_is_rejected(tmp_path: Path, coverage) -> None:
    assert coverage.main([str(tmp_path / "absent.xml")]) == coverage.USAGE_ERROR


def test_oversized_report_is_rejected(tmp_path: Path, coverage, monkeypatch) -> None:
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    monkeypatch.setattr(coverage, "MAX_REPORT_BYTES", 8)
    assert coverage.main([str(path)]) == coverage.USAGE_ERROR


@pytest.mark.parametrize("threshold", ["-0.1", "1.1", "nan"])
def test_invalid_thresholds_are_rejected(tmp_path: Path, coverage, threshold: str) -> None:
    path = write_report(tmp_path, VALID_ATTRIBUTES)
    assert coverage.main([str(path), "--branch-fail-under", threshold]) == coverage.USAGE_ERROR
