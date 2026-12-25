"""Object count and maximum defects inspection rules."""

from crystal_runtime.contracts import Detection
from crystal_runtime.rules.base import InspectionRuleConfig, RuleOutcome, RuleType


class ObjectCountRule:
    """Requires an exact count of detections for the configured label."""

    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        target = self._config.label
        expected = self._config.expected_count if self._config.expected_count is not None else 0
        matches = [
            d
            for d in detections
            if (target is None or d.label == target) and d.confidence >= self._config.min_confidence
        ]
        passed = len(matches) == expected
        return RuleOutcome(
            rule_type=RuleType.OBJECT_COUNT,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=f"Counted {len(matches)}/{expected} '{target or 'any'}' object(s).",
            details={"matched_count": len(matches), "expected_count": expected, "label": target},
        )


class MaxDefectsRule:
    """Requires at most max_count detections for the configured label (or all detections)."""

    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        target = self._config.label
        max_allowed = self._config.max_count if self._config.max_count is not None else 0
        matches = [
            d
            for d in detections
            if (target is None or d.label == target) and d.confidence >= self._config.min_confidence
        ]
        passed = len(matches) <= max_allowed
        return RuleOutcome(
            rule_type=RuleType.MAX_DEFECTS,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=f"Detected {len(matches)} defect(s) (max allowed {max_allowed}).",
            details={"matched_count": len(matches), "max_count": max_allowed, "label": target},
        )
