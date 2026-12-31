"""Explicit convolutional-autoencoder MSE score adapter and strict ONNX export."""

import copy
import hashlib
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch
from torch import nn


class ConvAutoencoder(nn.Module):
    """Small reconstruction model; its score is an image-wide mean squared error."""

    def __init__(self) -> None:
        super().__init__()
        self.reconstruction = nn.Sequential(
            nn.Conv2d(3, 4, 3, padding=1),
            nn.ReLU(),
            nn.Conv2d(4, 3, 3, padding=1),
            nn.Sigmoid(),
        )

    def forward(self, image):
        reconstructed = self.reconstruction(image)
        return ((image - reconstructed) ** 2).mean(dim=(1, 2, 3)).reshape(-1, 1)


def train_normal_autoencoder(
    images: torch.Tensor,
    *,
    steps: int = 20,
    seed: int = 42,
    initial_state: dict | None = None,
    validation_images: torch.Tensor | None = None,
) -> ConvAutoencoder:
    if (
        images.dtype != torch.float32
        or images.ndim != 4
        or images.shape[1] != 3
        or not torch.isfinite(images).all()
        or images.min() < 0
        or images.max() > 1
    ):
        raise ValueError("Training requires finite float32 NCHW RGB tensors in [0, 1].")
    if not 1 <= steps <= 10000:
        raise ValueError("Training steps must be between 1 and 10000.")
    torch.manual_seed(seed)
    model = ConvAutoencoder().to(images.device).train()
    if initial_state is not None:
        model.load_state_dict(initial_state, strict=True)
    optimizer = torch.optim.Adam(model.parameters(), lr=0.001)
    best_loss = float("inf")
    best_state = None
    for _ in range(steps):
        optimizer.zero_grad()
        model(images).mean().backward()
        optimizer.step()
        if validation_images is not None:
            with torch.inference_mode():
                loss = model(validation_images.to(images.device)).mean()
            if not torch.isfinite(loss):
                raise ValueError("Anomaly validation loss became nonfinite.")
            if float(loss) < best_loss:
                best_loss = float(loss)
                best_state = copy.deepcopy(model.state_dict())
    if best_state is not None:
        model.load_state_dict(best_state)
    return model.eval()


class CalibratedScoreExport(nn.Module):
    def __init__(self, raw_model: ConvAutoencoder, low: float, high: float):
        super().__init__()
        if not isinstance(raw_model, ConvAutoencoder):
            raise TypeError("Only crystal_conv_autoencoder version 1 is supported.")
        bounds = torch.tensor([low, high, high - low], dtype=torch.float32)
        if not torch.isfinite(bounds).all() or bounds[2] <= 0:
            raise ValueError("Invalid float32 calibration range.")
        self.raw_model = raw_model.eval()
        self.register_buffer("low", bounds[0])
        self.register_buffer("span", bounds[2])

    def forward(self, image):
        raw = self.raw_model(image).reshape(1, 1).float()
        return torch.clamp((raw - self.low) / self.span, 0.0, 1.0)


def export_score(
    raw_model: ConvAutoencoder,
    metadata: dict,
    examples: list[torch.Tensor],
    destination: Path,
) -> dict:
    if not examples:
        raise ValueError("Representative parity images are required.")
    preprocessing = metadata["preprocessing"]
    if (
        metadata.get("normalization_embedded") is not True
        or metadata.get("model_family") != "crystal_conv_autoencoder"
        or metadata.get("aggregation") != "mean_squared_reconstruction_error"
        or metadata.get("split") not in {"validation", "calibration"}
        or preprocessing.get("color_order") != "RGB"
        or preprocessing.get("resize") != "stretch"
        or preprocessing.get("interpolation") != "linear"
        or preprocessing.get("input_range") != "0_1"
        or list(preprocessing.get("mean", [])) != [0.0, 0.0, 0.0]
        or list(preprocessing.get("std", [])) != [255.0, 255.0, 255.0]
    ):
        raise ValueError("Unsupported anomaly calibration or preprocessing contract.")
    shape = (
        1,
        3,
        metadata["preprocessing"]["input_height"],
        metadata["preprocessing"]["input_width"],
    )
    for image in examples:
        if (
            tuple(image.shape) != shape
            or image.dtype != torch.float32
            or not torch.isfinite(image).all()
            or image.min() < 0
            or image.max() > 1
        ):
            raise ValueError("Parity image does not match the preprocessing contract.")
    wrapper = CalibratedScoreExport(
        raw_model, metadata["raw_low"], metadata["raw_high"]
    ).eval()
    torch.onnx.export(
        wrapper,
        examples[0],
        str(destination),
        opset_version=17,
        dynamo=False,
        input_names=["image"],
        output_names=["score"],
    )
    onnx.checker.check_model(onnx.load(str(destination)))
    session = ort.InferenceSession(str(destination), providers=["CPUExecutionProvider"])
    if len(session.get_inputs()) != 1 or len(session.get_outputs()) != 1:
        raise ValueError("Export violates the single-input/single-output contract.")
    deltas = []
    with torch.inference_mode():
        for image in examples:
            expected = wrapper(image).numpy()
            measured = session.run(["score"], {"image": image.numpy()})[0]
            if (
                measured.shape != (1, 1)
                or measured.dtype != np.float32
                or not np.isfinite(measured).all()
            ):
                raise ValueError("Export returned an invalid score tensor.")
            np.testing.assert_allclose(measured, expected, rtol=1e-4, atol=1e-5)
            deltas.append(float(np.max(np.abs(measured - expected))))
    return {
        "onnx_checksum": hashlib.sha256(destination.read_bytes()).hexdigest(),
        "absolute_tolerance": 1e-5,
        "relative_tolerance": 1e-4,
        "max_absolute_delta": max(deltas),
        "sample_count": len(examples),
        "score_semantics": "normalized_anomaly_score",
    }


def preprocess_bgr(image: np.ndarray, *, width: int, height: int) -> torch.Tensor:
    """The supported stretch/linear BGR-to-RGB, 0..255 normalization contract."""
    import cv2

    if image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("Anomaly images must contain three uint8 BGR channels.")
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    rgb = cv2.resize(rgb, (width, height), interpolation=cv2.INTER_LINEAR)
    tensor = np.ascontiguousarray(
        (rgb.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
    )
    return torch.from_numpy(tensor)
