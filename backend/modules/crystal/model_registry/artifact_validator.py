"""Standalone resource-limited parser. This is not a filesystem/network sandbox.

Executed with Python -I, a minimal environment, and a private working directory.
Never import application code or credentials in this process.
"""

import json
import os
import resource
import sys
from pathlib import Path

IMAGE_RANK = 4
BATCHED_OUTPUT_RANK = 3
CLASSIFICATION_BATCHED_RANK = 2
RGB_CHANNELS = 3
NMS_FREE_COLUMNS = 6


def _limits() -> dict:
    limits = {
        "cpu_seconds": (resource.RLIMIT_CPU, 10),
        "address_space_bytes": (resource.RLIMIT_AS, 2 * 1024**3),
        "file_bytes": (resource.RLIMIT_FSIZE, 64 * 1024),
        "open_files": (resource.RLIMIT_NOFILE, 64),
        "core_bytes": (resource.RLIMIT_CORE, 0),
    }
    for number, maximum in limits.values():
        resource.setrlimit(number, (maximum, maximum))
    return {name: resource.getrlimit(number)[0] for name, (number, _) in limits.items()}


def _input_contract(model_input, metadata: dict) -> None:
    shape = model_input.shape
    if model_input.type != "tensor(float)" or len(shape) != IMAGE_RANK or shape[1] != RGB_CHANNELS:
        raise ValueError("Only float32 NCHW RGB image inputs with three channels are supported.")
    if isinstance(shape[0], int) and shape[0] != 1:
        raise ValueError("Only single-image batches are supported.")
    if metadata.get("input_name", model_input.name) != model_input.name:
        raise ValueError("Configured input_name does not match the model.")
    for axis, key in ((2, "input_height"), (3, "input_width")):
        size = shape[axis]
        configured = metadata.get(key)
        if isinstance(size, int) and size > 0:
            if configured is not None and configured != size:
                raise ValueError("Configured input dimensions do not match the model.")
        elif not isinstance(configured, int) or configured <= 0:
            raise ValueError("Dynamic input dimensions require explicit metadata.")


def _output_contract(outputs, metadata: dict):
    name = metadata.get("output_name")
    if len(outputs) != 1 and not name:
        raise ValueError("Multi-output models require output_name.")
    selected = next((output for output in outputs if name is None or output.name == name), None)
    if selected is None:
        raise ValueError("Configured output_name does not match the model.")
    shape = selected.shape
    if selected.type != "tensor(float)" or len(shape) not in {2, 3}:
        raise ValueError("Only float32 detection tensors with rank 2 or 3 are supported.")
    if len(shape) == BATCHED_OUTPUT_RANK:
        if isinstance(shape[0], int) and shape[0] != 1:
            raise ValueError("Only single-image output batches are supported.")
        shape = shape[1:]
    output_format = metadata.get("output_format", "yolo_v8")
    if output_format == "nms_free":
        if shape[-1] != NMS_FREE_COLUMNS:
            raise ValueError("nms_free requires an Nx6 detection tensor.")
    elif output_format in {"yolo_v5", "yolo_v8"}:
        base = 5 if output_format == "yolo_v5" else 4
        classes = len(metadata.get("class_names", []))
        candidates = [
            axis
            for axis, size in enumerate(shape)
            if isinstance(size, int) and (size == base + classes if classes else size >= base + 1)
        ]
        layout = metadata.get("output_layout", "auto")
        axis = {"chw": 0, "hwc": 1}.get(layout)
        if (axis is None and len(candidates) != 1) or (axis is not None and axis not in candidates):
            raise ValueError(
                "Detection output layout is unsupported or ambiguous; specify metadata."
            )
    else:
        raise ValueError("Unsupported detection output format.")
    return selected


def _validate_advanced_io(inputs, outputs, signature: dict):
    if len(inputs) != 1 or len(outputs) != 1:
        raise ValueError("Advanced artifacts require exactly one input and one output.")
    model_input, model_output = inputs[0], outputs[0]
    if model_input.name != signature.get("input_name"):
        raise ValueError("Advanced input name does not match the signature.")
    if model_output.name != signature.get("output_name"):
        raise ValueError("Advanced output name does not match the signature.")
    if model_input.type != "tensor(float)" or model_output.type != "tensor(float)":
        raise ValueError("Advanced tensors must be float32.")
    if list(model_input.shape) != list(signature.get("input_shape", [])):
        raise ValueError("Advanced input shape does not match the signature.")
    if list(model_output.shape) != list(signature.get("output_shape", [])):
        raise ValueError("Advanced output shape does not match the signature.")
    input_shape = signature.get("input_shape", [])
    if len(input_shape) != IMAGE_RANK or input_shape[0] != 1 or input_shape[1] != RGB_CHANNELS:
        raise ValueError("Advanced input must be one three-channel NCHW image.")
    if any(not isinstance(value, int) or value <= 0 for value in input_shape[2:]):
        raise ValueError("Advanced input dimensions must be static and positive.")
    if signature.get("preprocessing", "stretch_rgb_normalized") != "stretch_rgb_normalized":
        raise ValueError("Unsupported advanced preprocessing contract.")
    return model_output


def _validate_anomaly_output(signature: dict) -> None:
    if signature.get("output_shape") != [1, 1]:
        raise ValueError("Anomaly output must have explicit shape [1, 1].")


def _validate_segmentation_output(signature: dict) -> None:
    output_shape = signature.get("output_shape", [])
    layout = signature.get("mask_layout", "NCHW")
    if layout == "NCHW":
        valid = len(output_shape) == IMAGE_RANK and output_shape[:2] == [1, 1]
    elif layout == "NHWC":
        valid = len(output_shape) == IMAGE_RANK and output_shape[0] == 1 and output_shape[3] == 1
    else:
        raise ValueError("Unsupported segmentation mask layout.")
    if not valid:
        raise ValueError("Segmentation output shape does not match its declared layout.")
    threshold = signature.get("mask_threshold", 0.5)
    if not isinstance(threshold, (int, float)) or not 0 <= threshold <= 1:
        raise ValueError("Segmentation threshold must be in [0, 1].")


def _validate_classification_output(signature: dict) -> None:
    output_shape = signature.get("output_shape", [])
    num_classes = signature.get("num_classes")
    if not isinstance(num_classes, int) or num_classes <= 0:
        raise ValueError("Classification requires a positive num_classes.")
    if len(output_shape) == CLASSIFICATION_BATCHED_RANK:
        if output_shape[0] != 1:
            raise ValueError("Classification output batch size must be 1.")
        if output_shape[1] != num_classes:
            raise ValueError(
                f"Classification output shape [{output_shape[1]}] "
                f"does not match num_classes={num_classes}."
            )
    elif len(output_shape) == 1:
        if output_shape[0] != num_classes:
            raise ValueError(
                f"Classification output shape [{output_shape[0]}] "
                f"does not match num_classes={num_classes}."
            )
    else:
        raise ValueError("Classification output must be rank 1 or 2.")
    class_names = signature.get("class_names", [])
    if class_names and len(class_names) != num_classes:
        raise ValueError(
            f"class_names length ({len(class_names)}) does not match num_classes ({num_classes})."
        )


def _advanced_contract(inputs, outputs, metadata: dict):
    signature = metadata.get("signature")
    if not isinstance(signature, dict):
        raise ValueError("Advanced artifacts require an explicit tensor signature.")
    selected = _validate_advanced_io(inputs, outputs, signature)
    task = metadata.get("task")
    if task == "anomaly":
        _validate_anomaly_output(signature)
    elif task == "segmentation":
        _validate_segmentation_output(signature)
    elif task == "classification":
        _validate_classification_output(signature)
    else:
        raise ValueError("Unsupported advanced task.")
    return selected


def _infer_signature(inputs, outputs, metadata: dict) -> dict:
    if len(inputs) != 1 or len(outputs) != 1:
        raise ValueError("Signature discovery requires one image input and one output.")
    signature = {
        "input_name": inputs[0].name,
        "output_name": outputs[0].name,
        "input_shape": inputs[0].shape,
        "output_shape": outputs[0].shape,
    }
    for key in ("mean", "std"):
        if key in metadata:
            signature[key] = metadata[key]
    if metadata["task"] == "classification":
        signature["num_classes"] = outputs[0].shape[-1]
        signature["class_names"] = metadata.get("class_names", [])
    elif metadata["task"] == "segmentation":
        shape = outputs[0].shape
        if len(shape) != IMAGE_RANK:
            raise ValueError("Binary segmentation requires a rank-four mask output.")
        signature["mask_layout"] = "NCHW" if shape[1] == 1 else "NHWC"
    return {**metadata, "signature": signature}


def validate(path: Path, metadata: dict, *, infer_signature: bool = False) -> dict:
    with path.open("rb") as artifact:
        header = artifact.read(2)
    if not header:
        raise ValueError("Artifact file is empty.")
    if header in {b"\x80\x02", b"\x80\x03", b"\x80\x04", b"\x80\x05"}:
        raise ValueError("Pickle checkpoints are forbidden.")
    import onnxruntime as ort  # noqa: PLC0415 - import only after enforcing resource limits

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    session = ort.InferenceSession(
        str(path), sess_options=options, providers=["CPUExecutionProvider"]
    )
    inputs, outputs = session.get_inputs(), session.get_outputs()
    if len(inputs) != 1 or not outputs:
        raise ValueError("ONNX model must have one image input and an output.")
    if metadata.get("task", "object_detection") in {"anomaly", "segmentation", "classification"}:
        if infer_signature and "signature" not in metadata:
            metadata = _infer_signature(inputs, outputs, metadata)
        selected = _advanced_contract(inputs, outputs, metadata)
    else:
        _input_contract(inputs[0], metadata)
        selected = _output_contract(outputs, metadata)
    return {
        "metadata": metadata,
        "inputs": [{"name": inputs[0].name, "shape": inputs[0].shape, "type": inputs[0].type}],
        "outputs": [{"name": selected.name, "shape": selected.shape, "type": selected.type}],
    }


def main() -> None:
    try:
        limits = _limits()
    except (ValueError, OSError):
        sys.stdout.write(
            json.dumps({"valid": False, "error": "Validator resource limits are unavailable."})
        )
        return
    try:
        if sys.argv[3:] == ["--infer-signature"]:
            details = validate(Path(sys.argv[1]), json.loads(sys.argv[2]), infer_signature=True)
        else:
            details = validate(Path(sys.argv[1]), json.loads(sys.argv[2]))
    except ImportError:
        result = {"valid": False, "error": "ONNX Runtime is required for artifact validation."}
    except ValueError as exc:
        result = {"valid": False, "error": str(exc)}
    except Exception:
        result = {"valid": False, "error": "ONNX artifact is invalid or unsupported."}
    else:
        result = {
            "valid": True,
            **details,
            "isolation": {
                "pid": os.getpid(),
                "python_isolated": sys.flags.isolated,
                **limits,
            },
        }
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
