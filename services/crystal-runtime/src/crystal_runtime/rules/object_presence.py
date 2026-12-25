"""Object presence and object absence inspection rules."""

from crystal_runtime.contracts import Detection
from crystal_runtime.rules.base import InspectionRuleConfig, RuleOutcome, RuleType


class ObjectPresenceRule:
    """Requires at least one detection of the configured label above min_confidence."""

    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        target = self._config.label
        matches = [
            d
            for d in detections
            if (target is None or d.label == target) and d.confidence >= self._config.min_confidence
        ]
        passed = len(matches) > 0
        return RuleOutcome(
            rule_type=RuleType.OBJECT_PRESENCE,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=(
                f"Found {len(matches)} '{target or 'any'}' object(s)."
                if passed
                else f"Required object '{target or 'any'}' not detected."
            ),
            details={"matched_count": len(matches), "label": target},
        )


class ObjectAbsenceRule:
    """Requires zero detections of the configured label above min_confidence."""

    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        target = self._config.label
        matches = [
            d
            for d in detections
            if (target is None or d.label == target) and d.confidence >= self._config.min_confidence
        ]
        passed = len(matches) == 0
        return RuleOutcome(
            rule_type=RuleType.OBJECT_ABSENCE,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=(
                f"No '{target or 'any'}' object detected."
                if passed
                else f"Forbidden object '{target or 'any'}' detected ({len(matches)})."
            ),
            details={"matched_count": len(matches), "label": target},
        )
