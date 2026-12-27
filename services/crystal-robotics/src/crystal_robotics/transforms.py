"""Rigid SE(3) transform validation shared by the robotics contracts."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray


def validate_rigid_transform(value: NDArray[np.float64]) -> NDArray[np.float64]:
    """Validate a finite, right-handed 4x4 homogeneous transform with meters."""

    transform = np.asarray(value, dtype=np.float64)
    if transform.shape != (4, 4) or not np.isfinite(transform).all():
        raise ValueError("Transform must be a finite 4x4 matrix.")
    if not np.allclose(transform[3], [0.0, 0.0, 0.0, 1.0], atol=1e-8, rtol=0):
        raise ValueError("Transform must have homogeneous bottom row [0, 0, 0, 1].")
    rotation = transform[:3, :3]
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-6, rtol=0):
        raise ValueError("Transform rotation must be orthonormal.")
    if not np.isclose(np.linalg.det(rotation), 1.0, atol=1e-6, rtol=0):
        raise ValueError("Transform rotation must be right-handed with determinant +1.")
    return transform.copy()


__all__ = ["validate_rigid_transform"]
