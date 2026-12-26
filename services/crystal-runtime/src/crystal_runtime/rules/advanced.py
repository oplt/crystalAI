"""Typed rules for advanced computer-vision outputs."""

import re

from crystal_runtime.contracts import Detection
from crystal_runtime.rules.base import InspectionRuleConfig, RuleOutcome, RuleType


class AnomalyThresholdRule:
    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        limit = self._config.max_anomaly_score
        score = max((d.anomaly_score or 0.0) for d in detections) if detections else 0.0
        passed = limit is None or score <= limit
        return RuleOutcome(
            rule_type=RuleType.ANOMALY_THRESHOLD,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=(
                f"Anomaly score {score:.6f} {'is within' if passed else 'exceeds'} limit {limit}."
            ),
            details={"anomaly_score": score, "max_anomaly_score": limit},
        )


class MaskAreaLimitRule:
    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        limit = self._config.max_mask_area_px
        area = sum(d.area_px or 0.0 for d in detections)
        passed = limit is None or area <= limit
        return RuleOutcome(
            rule_type=RuleType.MASK_AREA_LIMIT,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=(
                f"Segmentation area {area:.2f}px "
                f"{'is within' if passed else 'exceeds'} limit {limit}."
            ),
            details={"area_px": area, "max_mask_area_px": limit},
        )


class DimensionToleranceRule:
    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        name = self._config.measurement_name
        nominal = self._config.nominal
        tolerance = self._config.tolerance
        values = [d.measurements[name] for d in detections if name and name in d.measurements]
        measured = values[0] if values else None
        passed = (
            measured is not None
            and nominal is not None
            and tolerance is not None
            and abs(measured - nominal) <= tolerance
        )
        return RuleOutcome(
            rule_type=RuleType.DIMENSION_TOLERANCE,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message=(
                f"{name or 'Measurement'} {measured:.6f} is within tolerance."
                if passed
                else f"{name or 'Measurement'} is outside tolerance."
            ),
            details={
                "measurement_name": name,
                "measured": measured,
                "nominal": nominal,
                "tolerance": tolerance,
            },
        )


class TextValidationRule:
    def __init__(self, config: InspectionRuleConfig) -> None:
        self._config = config

    def evaluate(self, detections: list[Detection]) -> RuleOutcome:
        texts = [
            d.text or ""
            for d in detections
            if d.text
            and d.text_confidence is not None
            and d.text_confidence >= self._config.min_confidence
        ]
        joined = "\n".join(text for text in texts if text)
        if self._config.expected_text is not None:
            passed = self._config.expected_text in texts
        elif self._config.text_pattern:
            passed = re.search(self._config.text_pattern, joined) is not None
        else:
            passed = bool(joined)
        return RuleOutcome(
            rule_type=RuleType.TEXT_VALIDATION,
            passed=passed,
            decision_on_fail=self._config.decision_on_fail,
            message="OCR text validation passed." if passed else "OCR text validation failed.",
            details={
                "texts": texts,
                "expected_text": self._config.expected_text,
                "text_pattern": self._config.text_pattern,
            },
        )
