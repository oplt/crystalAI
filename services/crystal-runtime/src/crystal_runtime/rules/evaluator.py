"""Sequential inspection rule evaluator."""

from pydantic import AliasChoices, BaseModel, Field

from crystal_runtime.contracts import Detection
from crystal_runtime.rules.advanced import (
    AnomalyThresholdRule,
    DimensionToleranceRule,
    MaskAreaLimitRule,
    TextValidationRule,
)
from crystal_runtime.rules.base import (
    InspectionDecision,
    InspectionRule,
    InspectionRuleConfig,
    RuleOutcome,
    RuleType,
)
from crystal_runtime.rules.confidence import ConfidenceThresholdRule
from crystal_runtime.rules.object_count import MaxDefectsRule, ObjectCountRule
from crystal_runtime.rules.object_presence import ObjectAbsenceRule, ObjectPresenceRule


class EvaluationResult(BaseModel):
    """Aggregated decision and per-rule outcomes."""

    decision: InspectionDecision
    results: list[RuleOutcome] = Field(
        default_factory=list,
        validation_alias=AliasChoices("results", "outcomes"),
    )

    @property
    def outcomes(self) -> list[RuleOutcome]:
        """Backward-compatible alias for the serialized ``results`` field."""
        return self.results


def build_rule(config: InspectionRuleConfig) -> InspectionRule:
    """Instantiate a concrete rule from validated configuration."""
    if config.rule_type == RuleType.OBJECT_PRESENCE:
        return ObjectPresenceRule(config)
    if config.rule_type == RuleType.OBJECT_ABSENCE:
        return ObjectAbsenceRule(config)
    if config.rule_type == RuleType.OBJECT_COUNT:
        return ObjectCountRule(config)
    if config.rule_type == RuleType.CONFIDENCE_THRESHOLD:
        return ConfidenceThresholdRule(config)
    if config.rule_type == RuleType.MAX_DEFECTS:
        return MaxDefectsRule(config)
    if config.rule_type == RuleType.ANOMALY_THRESHOLD:
        return AnomalyThresholdRule(config)
    if config.rule_type == RuleType.MASK_AREA_LIMIT:
        return MaskAreaLimitRule(config)
    if config.rule_type == RuleType.DIMENSION_TOLERANCE:
        return DimensionToleranceRule(config)
    if config.rule_type == RuleType.TEXT_VALIDATION:
        return TextValidationRule(config)
    raise ValueError(f"Unsupported rule type: {config.rule_type}")


class RuleEvaluator:
    """Evaluates a sequence of inspection rules and produces PASS, FAIL, or REVIEW."""

    def __init__(self, rules: list[InspectionRuleConfig]) -> None:
        self._rules = [build_rule(r) for r in rules]

    def evaluate(self, detections: list[Detection]) -> EvaluationResult:
        outcomes = [rule.evaluate(detections) for rule in self._rules]
        decision = InspectionDecision.PASS
        for outcome in outcomes:
            if not outcome.passed:
                if outcome.decision_on_fail == "FAIL":
                    decision = InspectionDecision.FAIL
                    break
                decision = InspectionDecision.REVIEW
        return EvaluationResult(decision=decision, results=outcomes)
