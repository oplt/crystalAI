"""Typed safety contracts for advanced Crystal recipe stages."""

import pytest
from backend.modules.crystal.recipes.schemas import RecipeVersionCreate
from pydantic import ValidationError


def test_recipe_api_schema_rejects_unknown_provider():
    with pytest.raises(ValidationError):
        RecipeVersionCreate(
            version="1",
            model_version_id="model",
            stages=[{"provider": "unknown"}],
        )


def test_recipe_api_schema_rejects_artifact_task_conflict():
    with pytest.raises(ValidationError):
        RecipeVersionCreate(
            version="1",
            model_version_id="model",
            stages=[
                {
                    "provider": "anomaly",
                    "artifacts": [
                        {
                            "model_version_id": "artifact",
                            "checksum": "0" * 64,
                            "task": "segmentation",
                        }
                    ],
                    "signature": {
                        "input_name": "images",
                        "output_name": "score",
                        "input_shape": [1, 3, 8, 8],
                        "output_shape": [1, 1],
                        "task": "anomaly",
                    },
                }
            ],
        )


def test_measurement_and_ocr_do_not_require_detection_artifacts():
    measurement = RecipeVersionCreate(
        version="1",
        model_version_id="model",
        stages=[
            {
                "provider": "measurement",
                "calibration": {"calibration_version_id": "calibration"},
                "request": {"points": [[1, 2], [3, 4]], "roi": [0, 0, 10, 10]},
            }
        ],
    )
    ocr = RecipeVersionCreate(
        version="1",
        model_version_id="model",
        stages=[{"provider": "ocr", "options": {"language": "eng"}}],
    )
    assert measurement.stages[0].provider == "measurement"
    assert ocr.stages[0].provider == "ocr"


def test_recipe_api_schema_rejects_unsupported_provider_options():
    with pytest.raises(ValidationError):
        RecipeVersionCreate(
            version="1",
            model_version_id="model",
            stages=[{"provider": "ocr", "options": {"executable": "/untrusted/ocr"}}],
        )

    with pytest.raises(ValidationError):
        RecipeVersionCreate(
            version="1",
            model_version_id="model",
            stages=[
                {
                    "provider": "measurement",
                    "calibration": {"calibration_version_id": "calibration"},
                    "request": {
                        "points": [[1, 2], [3, 4]],
                        "roi": [0, 0, 10, 10],
                        "unhandled_option": True,
                    },
                }
            ],
        )
