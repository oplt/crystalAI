"""Classification evaluation and promotion require measured, per-class results."""

import pytest
from backend.modules.crystal.evaluation.schemas import EvaluationArtifactLink, PromotionPolicy
from backend.modules.crystal.evaluation.service import evaluate_promotion_policy, run_evaluation


def link():
    return EvaluationArtifactLink(
        model_version_id="model-v1",
        model_checksum="a" * 64,
        dataset_version_id="dataset-v1",
        dataset_checksum="b" * 64,
        task_type="classification",
    )


def test_classification_reports_accuracy_and_macro_f1_and_gates_promotion():
    report = run_evaluation(
        link=link(), inputs={"gt_labels": [0, 0, 1, 1], "pred_labels": [0, 1, 1, 1]}
    )
    assert report.classification.accuracy == 0.75
    assert report.classification.macro_f1 == pytest.approx((2 / 3 + 0.8) / 2)
    assert report.classification.sample_count == 4
    assert not evaluate_promotion_policy(
        report, PromotionPolicy(min_classification_accuracy=0.8)
    ).approved


@pytest.mark.parametrize("labels,predictions", [([], []), ([0], []), ([True], [0]), ([-1], [0])])
def test_classification_rejects_empty_misaligned_or_invalid_labels(labels, predictions):
    with pytest.raises(ValueError):
        run_evaluation(link=link(), inputs={"gt_labels": labels, "pred_labels": predictions})
