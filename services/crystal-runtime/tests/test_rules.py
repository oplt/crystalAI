"""Tests for Crystal inspection rules and RuleEvaluator."""

import pytest

from crystal_runtime.contracts import BoundingBox, Detection
from crystal_runtime.rules import (
    InspectionDecision,
    InspectionRuleConfig,
    RuleEvaluator,
    RuleType,
)


def _det(label: str, confidence: float) -> Detection:
    return Detection(
        class_id=0,
        label=label,
        confidence=confidence,
        bbox=BoundingBox(x1=0, y1=0, x2=10, y2=10),
    )


def test_rule_evaluator_pass_fail_review() -> None:
    rules = [
        InspectionRuleConfig(rule_type=RuleType.OBJECT_PRESENCE, label="cap", min_confidence=0.5),
        InspectionRuleConfig(
            rule_type=RuleType.OBJECT_ABSENCE, label="scratch", min_confidence=0.5
        ),
        InspectionRuleConfig(
            rule_type=RuleType.OBJECT_COUNT, label="screw", expected_count=2, min_confidence=0.5
        ),
        InspectionRuleConfig(
            rule_type=RuleType.CONFIDENCE_THRESHOLD,
            label="cap",
            min_confidence=0.85,
            decision_on_fail="REVIEW",
        ),
        InspectionRuleConfig(
            rule_type=RuleType.MAX_DEFECTS, label="dent", max_count=1, min_confidence=0.5
        ),
    ]
    evaluator = RuleEvaluator(rules)

    # All pass
    res_pass = evaluator.evaluate(
        [_det("cap", 0.92), _det("screw", 0.9), _det("screw", 0.88), _det("dent", 0.6)]
    )
    assert res_pass.decision == InspectionDecision.PASS

    # Confidence below 0.85 triggers REVIEW
    res_review = evaluator.evaluate([_det("cap", 0.70), _det("screw", 0.9), _det("screw", 0.88)])
    assert res_review.decision == InspectionDecision.REVIEW

    # Scratch present triggers FAIL
    res_fail = evaluator.evaluate(
        [_det("cap", 0.92), _det("screw", 0.9), _det("screw", 0.88), _det("scratch", 0.8)]
    )
    assert res_fail.decision == InspectionDecision.FAIL


@pytest.mark.parametrize(
    "config",
    [
        {"rule_type": RuleType.OBJECT_COUNT, "label": "screw"},
        {"rule_type": RuleType.MAX_DEFECTS, "label": "dent"},
    ],
)
def test_count_rules_require_explicit_limits(config: dict) -> None:
    with pytest.raises(ValueError):
        InspectionRuleConfig(**config)


def test_fail_decision_overrides_an_earlier_review() -> None:
    evaluator = RuleEvaluator(
        [
            InspectionRuleConfig(
                rule_type=RuleType.OBJECT_PRESENCE,
                label="cap",
                decision_on_fail="REVIEW",
            ),
            InspectionRuleConfig(
                rule_type=RuleType.OBJECT_ABSENCE,
                label="scratch",
                decision_on_fail="FAIL",
            ),
        ]
    )

    result = evaluator.evaluate([_det("scratch", 0.9)])

    assert result.decision == InspectionDecision.FAIL
