"""Detection postprocessing, coordinate restoration, and NMS."""

import numpy as np

from crystal_runtime.config import ModelMetadata, OutputLayout, SupportedOutputFormat
from crystal_runtime.contracts import BoundingBox, Detection, InferenceResult, PreprocessMetadata
from crystal_runtime.exceptions import UnsupportedModelFormatError


def non_max_suppression(
    boxes: np.ndarray,
    scores: np.ndarray,
    class_ids: np.ndarray,
    iou_threshold: float,
    max_detections: int | None,
) -> list[int]:
    """Perform class-aware Non-Maximum Suppression on xyxy boxes."""
    if len(boxes) == 0:
        return []

    order = np.argsort(-scores)
    detection_limit = len(boxes) if max_detections is None else max_detections
    keep: list[int] = []

    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 2]
    y2 = boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)

    while len(order) > 0 and len(keep) < detection_limit:
        idx = int(order[0])
        keep.append(idx)
        if len(order) == 1:
            break

        rest = order[1:]
        same_class = class_ids[rest] == class_ids[idx]

        xx1 = np.maximum(x1[idx], x1[rest])
        yy1 = np.maximum(y1[idx], y1[rest])
        xx2 = np.minimum(x2[idx], x2[rest])
        yy2 = np.minimum(y2[idx], y2[rest])

        inter_w = np.maximum(0.0, xx2 - xx1)
        inter_h = np.maximum(0.0, yy2 - yy1)
        inter = inter_w * inter_h

        union = areas[idx] + areas[rest] - inter
        iou = np.where(union > 0.0, inter / union, 0.0)

        suppress = same_class & (iou > iou_threshold)
        order = rest[~suppress]

    return keep


def restore_boxes(
    boxes: np.ndarray,
    preprocess_meta: PreprocessMetadata,
    normalized: bool,
) -> np.ndarray:
    """Restore xyxy boxes from model input space back to original image pixel space."""
    if len(boxes) == 0:
        return boxes

    restored = boxes.astype(np.float32).copy()
    if normalized:
        restored[:, [0, 2]] *= preprocess_meta.input_width
        restored[:, [1, 3]] *= preprocess_meta.input_height

    restored[:, [0, 2]] = (
        restored[:, [0, 2]] - preprocess_meta.pad_x
    ) / preprocess_meta.scale_x + preprocess_meta.crop_x
    restored[:, [1, 3]] = (
        restored[:, [1, 3]] - preprocess_meta.pad_y
    ) / preprocess_meta.scale_y + preprocess_meta.crop_y

    restored[:, [0, 2]] = np.clip(restored[:, [0, 2]], 0.0, float(preprocess_meta.original_width))
    restored[:, [1, 3]] = np.clip(restored[:, [1, 3]], 0.0, float(preprocess_meta.original_height))
    return restored


def _cxcywh_to_xyxy(boxes: np.ndarray) -> np.ndarray:
    """Convert [cx, cy, w, h] boxes to [x1, y1, x2, y2]."""
    xyxy = np.empty_like(boxes, dtype=np.float32)
    half_w = boxes[:, 2] / 2.0
    half_h = boxes[:, 3] / 2.0
    xyxy[:, 0] = boxes[:, 0] - half_w
    xyxy[:, 1] = boxes[:, 1] - half_h
    xyxy[:, 2] = boxes[:, 0] + half_w
    xyxy[:, 3] = boxes[:, 1] + half_h
    return xyxy


def _select_primary_output(
    raw_outputs: dict[str, np.ndarray], output_name: str | None
) -> np.ndarray:
    if not raw_outputs:
        raise UnsupportedModelFormatError("Inference returned no output tensors.")
    if output_name is not None:
        if output_name not in raw_outputs:
            raise UnsupportedModelFormatError(
                f"Configured output '{output_name}' not found in outputs: {list(raw_outputs)}"
            )
        return raw_outputs[output_name]
    return next(iter(raw_outputs.values()))


def _yolo_predictions(
    tensor: np.ndarray,
    format_name: str,
    output_layout: OutputLayout,
    class_count: int | None,
    min_channels: int,
) -> np.ndarray:
    """Return YOLO predictions as ``(boxes, channels)`` without guessing layout."""
    if tensor.ndim == 3 and tensor.shape[0] == 1:
        tensor = tensor[0]
    if tensor.ndim != 2:
        raise UnsupportedModelFormatError(
            f"Unsupported {format_name} output rank {tensor.ndim}; expected 2D or a batch of 1."
        )

    expected_channels = min_channels - 1 + class_count if class_count is not None else None

    def valid_channels(dimension: int) -> bool:
        if expected_channels is not None:
            return dimension == expected_channels
        return dimension >= min_channels

    layout = OutputLayout(output_layout)
    if layout == OutputLayout.CHW:
        if not valid_channels(tensor.shape[0]):
            raise UnsupportedModelFormatError(
                f"Unsupported {format_name} CHW output shape {tensor.shape}; "
                f"expected {expected_channels or f'at least {min_channels}'} channels."
            )
        return tensor.T
    if layout == OutputLayout.HWC:
        if not valid_channels(tensor.shape[1]):
            raise UnsupportedModelFormatError(
                f"Unsupported {format_name} HWC output shape {tensor.shape}; "
                f"expected {expected_channels or f'at least {min_channels}'} channels."
            )
        return tensor

    candidates: list[OutputLayout] = []
    if valid_channels(tensor.shape[0]):
        candidates.append(OutputLayout.CHW)
    if valid_channels(tensor.shape[1]):
        candidates.append(OutputLayout.HWC)
    if not candidates:
        raise UnsupportedModelFormatError(
            f"Unsupported {format_name} output shape {tensor.shape}; "
            f"expected at least {min_channels} channels in one dimension."
        )
    if len(candidates) > 1:
        raise UnsupportedModelFormatError(
            f"Unsupported {format_name} output shape {tensor.shape}; ambiguous layout. "
            "Set output_layout to 'chw' or 'hwc', or provide class_names."
        )
    return tensor.T if candidates[0] == OutputLayout.CHW else tensor


def _validate_probabilities(values: np.ndarray) -> None:
    if np.any((values < 0) | (values > 1)):
        raise UnsupportedModelFormatError("Detection probabilities must be in [0, 1].")


def _validate_boxes(boxes: np.ndarray) -> None:
    if np.any(boxes[:, 2:] <= boxes[:, :2]):
        raise UnsupportedModelFormatError("Detection boxes must have positive width and height.")


def _decode_yolo_v8(
    tensor: np.ndarray,
    confidence_threshold: float,
    output_layout: OutputLayout = OutputLayout.AUTO,
    class_count: int | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    preds = _yolo_predictions(tensor, "yolo_v8", output_layout, class_count, min_channels=5)
    boxes_cxcywh = preds[:, :4]
    class_scores = preds[:, 4:]
    _validate_probabilities(class_scores)
    class_ids = np.argmax(class_scores, axis=1)
    scores = class_scores[np.arange(len(preds)), class_ids]

    # YOLO can emit negative or zero width/height for low-quality anchors;
    # those can never form a valid xyxy box, so filter them before conversion.
    mask = (
        (scores >= confidence_threshold)
        & (scores > 0)
        & (boxes_cxcywh[:, 2] > 0)
        & (boxes_cxcywh[:, 3] > 0)
    )
    return _cxcywh_to_xyxy(boxes_cxcywh[mask]), scores[mask], class_ids[mask]


def _decode_yolo_v5(
    tensor: np.ndarray,
    confidence_threshold: float,
    output_layout: OutputLayout = OutputLayout.AUTO,
    class_count: int | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    preds = _yolo_predictions(tensor, "yolo_v5", output_layout, class_count, min_channels=6)
    boxes_cxcywh = preds[:, :4]
    objectness = preds[:, 4:5]
    _validate_probabilities(preds[:, 4:])
    class_scores = preds[:, 5:] * objectness
    class_ids = np.argmax(class_scores, axis=1)
    scores = class_scores[np.arange(len(preds)), class_ids]

    # Filter out non-positive width/height anchors — they can never form a
    # valid xyxy box regardless of confidence.
    mask = (
        (scores >= confidence_threshold)
        & (scores > 0)
        & (boxes_cxcywh[:, 2] > 0)
        & (boxes_cxcywh[:, 3] > 0)
    )
    return _cxcywh_to_xyxy(boxes_cxcywh[mask]), scores[mask], class_ids[mask]


def _decode_nms_free(
    tensor: np.ndarray, confidence_threshold: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if tensor.ndim == 3 and tensor.shape[0] == 1:
        tensor = tensor[0]
    if tensor.ndim != 2 or tensor.shape[1] != 6:
        raise UnsupportedModelFormatError(
            f"Unsupported nms_free output shape {tensor.shape}; expected (1, N, 6) or (N, 6)."
        )

    scores = tensor[:, 4]
    _validate_probabilities(scores)
    ids = tensor[:, 5]
    if np.any((ids < 0) | (ids != np.floor(ids))):
        raise UnsupportedModelFormatError("Detection class IDs must be nonnegative integers.")
    mask = (scores >= confidence_threshold) & (scores > 0)
    filtered = tensor[mask]
    return filtered[:, :4], filtered[:, 4], filtered[:, 5].astype(np.int64)


def postprocess_detections(
    inference_result: InferenceResult,
    model_meta: ModelMetadata,
    preprocess_meta: PreprocessMetadata,
    confidence_threshold: float,
    iou_threshold: float,
    max_detections: int | None,
) -> list[Detection]:
    """Decode raw model outputs, restore coordinates, and apply NMS when required."""
    raw_tensor = _select_primary_output(inference_result.raw_outputs, model_meta.output_name)
    if not np.issubdtype(raw_tensor.dtype, np.number) or not np.isfinite(raw_tensor).all():
        raise UnsupportedModelFormatError("Detection output must contain only finite numbers.")

    class_count = len(model_meta.class_names) if model_meta.class_names else None
    if model_meta.output_format == SupportedOutputFormat.YOLO_V8:
        boxes, scores, class_ids = _decode_yolo_v8(
            raw_tensor,
            confidence_threshold,
            output_layout=model_meta.output_layout,
            class_count=class_count,
        )
        needs_nms = True
    elif model_meta.output_format == SupportedOutputFormat.YOLO_V5:
        boxes, scores, class_ids = _decode_yolo_v5(
            raw_tensor,
            confidence_threshold,
            output_layout=model_meta.output_layout,
            class_count=class_count,
        )
        needs_nms = True
    elif model_meta.output_format == SupportedOutputFormat.NMS_FREE:
        boxes, scores, class_ids = _decode_nms_free(raw_tensor, confidence_threshold)
        needs_nms = False
    else:
        raise UnsupportedModelFormatError(f"Unsupported output format: {model_meta.output_format}")

    if len(boxes) == 0:
        return []

    _validate_boxes(boxes)
    if class_count is not None and np.any(class_ids >= class_count):
        raise UnsupportedModelFormatError("Detection class ID exceeds configured class names.")

    if needs_nms:
        keep = non_max_suppression(boxes, scores, class_ids, iou_threshold, max_detections)
    else:
        order = np.argsort(-scores)
        if max_detections is not None:
            order = order[:max_detections]
        keep = [int(i) for i in order]

    boxes = restore_boxes(boxes[keep], preprocess_meta, normalized=model_meta.normalized_boxes)
    scores = scores[keep]
    class_ids = class_ids[keep]

    # Boxes that were entirely outside the original image get clipped to
    # zero area (x1 == x2 or y1 == y2) by restore_boxes. Filter them out
    # instead of failing the entire frame.
    if len(boxes) > 0:
        valid = (boxes[:, 2] > boxes[:, 0]) & (boxes[:, 3] > boxes[:, 1])
        boxes = boxes[valid]
        scores = scores[valid]
        class_ids = class_ids[valid]
    _validate_boxes(boxes)

    detections: list[Detection] = []
    for box, score, cls_id in zip(boxes, scores, class_ids, strict=True):
        cls_int = int(cls_id)
        label = (
            model_meta.class_names[cls_int]
            if 0 <= cls_int < len(model_meta.class_names)
            else f"class_{cls_int}"
        )
        detections.append(
            Detection(
                class_id=cls_int,
                label=label,
                confidence=float(score),
                bbox=BoundingBox(
                    x1=float(box[0]),
                    y1=float(box[1]),
                    x2=float(box[2]),
                    y2=float(box[3]),
                ),
            )
        )
    return detections


class DetectionPostprocessor:
    """Reusable postprocessor bound to model and threshold metadata."""

    def __init__(
        self,
        model_meta: ModelMetadata,
        confidence_threshold: float = 0.25,
        iou_threshold: float = 0.45,
        max_detections: int | None = 100,
    ) -> None:
        self.model_meta = model_meta
        self.confidence_threshold = confidence_threshold
        self.iou_threshold = iou_threshold
        self.max_detections = max_detections

    def process(
        self, inference_result: InferenceResult, preprocess_meta: PreprocessMetadata
    ) -> list[Detection]:
        return postprocess_detections(
            inference_result=inference_result,
            model_meta=self.model_meta,
            preprocess_meta=preprocess_meta,
            confidence_threshold=self.confidence_threshold,
            iou_threshold=self.iou_threshold,
            max_detections=self.max_detections,
        )

    def __call__(
        self, inference_result: InferenceResult, preprocess_meta: PreprocessMetadata
    ) -> list[Detection]:
        return self.process(inference_result, preprocess_meta)


DetectionPostProcessor = DetectionPostprocessor

__all__ = [
    "DetectionPostProcessor",
    "DetectionPostprocessor",
    "non_max_suppression",
    "postprocess_detections",
    "restore_boxes",
]
