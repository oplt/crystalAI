"""Confidence threshold inspection rule."""

from crystal_runtime.contracts import Detection
from crystal_runtime.rules.base import InspectionRuleConfig, RuleOutcome, RuleType


class ConfidenceThresholdRule:
    """Requires all matching detections to meet min_confidence."""

    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        target = self._config.label
        threshold = self._config.min_confidence
        matching = [d for d in detections if target is None or d.label == target]
        below = [d for d in matching if d.confidence < threshold]
        passed = len(below) == 0
        return RuleOutcome(
            rule_type=RuleType.CONFIDENCE_THRESHOLD,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=(
                f"All {len(matching)} detection(s) meet confidence >= {threshold}."
                if passed
                else f"{len(below)} detection(s) below confidence {threshold}."
            ),
            details={
                "total_matching": len(matching),
                "below_threshold": len(below),
                "min_confidence": threshold,
            },
        )
