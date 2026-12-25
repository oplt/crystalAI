"""CPU-based ONNX Runtime object detection provider."""

import time
from pathlib import Path

import numpy as np
import onnxruntime as ort

from crystal_runtime.config import ModelMetadata, RuntimeConfig
from crystal_runtime.contracts import InferenceResult, PreprocessedTensor
from crystal_runtime.exceptions import InferenceError, UnsupportedModelFormatError


def _static_dimension(value: object) -> int | None:
    """Return a positive static ONNX dimension, if one is available."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


class OnnxObjectDetectionProvider:
    """Run a single-input object detection model on CPU execution."""

    def __init__(
        self,
        model_path: str | Path | None = None,
        metadata: ModelMetadata | None = None,
        config: RuntimeConfig | None = None,
    ) -> None:
        self._metadata = metadata or ModelMetadata()
        self._config = config or RuntimeConfig()
        self._session = None
        self._model_path: Path | None = None
        self._input_name: str | None = None
        self._output_names: list[str] = []
        self._input_name_configured = self._metadata.input_name is not None
        self._dimensions_configured = {
            "input_width": "input_width" in self._metadata.model_fields_set,
            "input_height": "input_height" in self._metadata.model_fields_set,
        }
        if model_path is not None:
            self.load(model_path)

    @property
    def name(self) -> str:
        return "onnx-cpu"

    @property
    def metadata(self) -> ModelMetadata:
        return self._metadata

    @property
    def model_path(self) -> Path | None:
        return self._model_path

    def load(self, model_path: str | Path) -> None:
        """Load an ONNX file and validate its supported input/output contract."""
        path = Path(model_path)
        if not path.exists():
            raise InferenceError(f"ONNX model file not found: {path}")
        if not path.is_file():
            raise InferenceError(f"ONNX model path is not a file: {path}")
        if path.suffix and path.suffix.lower() != ".onnx":
            raise UnsupportedModelFormatError(
                f"Unsupported model file extension '{path.suffix}'; expected '.onnx'."
            )

        self.close()
        session_options = ort.SessionOptions()
        session_options.intra_op_num_threads = self._config.onnx_intra_op_threads
        session_options.inter_op_num_threads = self._config.onnx_inter_op_threads
        try:
            session = ort.InferenceSession(
                str(path),
                sess_options=session_options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:
            raise InferenceError(f"Failed to load ONNX model '{path}': {exc}") from exc

        self._session = session
        self._model_path = path
        try:
            self._validate_model_io()
        except Exception:
            self.close()
            raise

    def _validate_model_io(self) -> None:
        if self._session is None:
            raise InferenceError("ONNX model is not loaded.")
        inputs = self._session.get_inputs()
        outputs = self._session.get_outputs()
        if len(inputs) != 1:
            raise UnsupportedModelFormatError(
                f"Expected exactly 1 model input, found {len(inputs)}."
            )
        if not outputs:
            raise UnsupportedModelFormatError("ONNX model has no outputs.")

        model_input = inputs[0]
        if len(model_input.shape) != 4:
            raise UnsupportedModelFormatError(
                f"Expected 4D NCHW input tensor, found shape {model_input.shape}."
            )
        if model_input.type != "tensor(float)":
            raise UnsupportedModelFormatError(
                f"Unsupported input type '{model_input.type}'; expected 'tensor(float)'."
            )
        if self._input_name_configured and self._metadata.input_name != model_input.name:
            raise UnsupportedModelFormatError(
                f"Model input name '{model_input.name}' does not match "
                f"configured '{self._metadata.input_name}'."
            )
        self._input_name = model_input.name
        self._metadata.input_name = model_input.name
        self._validate_input_shape(model_input.shape)

        output_names = [output.name for output in outputs]
        if self._metadata.output_name is not None:
            if self._metadata.output_name not in output_names:
                raise UnsupportedModelFormatError(
                    f"Configured output '{self._metadata.output_name}' not in {output_names}."
                )
            self._output_names = [self._metadata.output_name]
        else:
            # The first output is the primary detection output. Callers with
            # multi-output models can select one explicitly with output_name.
            self._output_names = [output_names[0]]

    def _validate_input_shape(self, shape: list[object]) -> None:
        channels = _static_dimension(shape[1])
        if channels is not None and channels != 3:
            raise UnsupportedModelFormatError(
                f"Expected a three-channel NCHW input, found shape {shape}."
            )

        for axis, field in ((2, "input_height"), (3, "input_width")):
            static_value = _static_dimension(shape[axis])
            if static_value is None:
                continue
            configured = getattr(self._metadata, field)
            if self._dimensions_configured[field] and configured != static_value:
                raise UnsupportedModelFormatError(
                    f"Model {field} ({static_value}) does not match configured value {configured}."
                )
            if not self._dimensions_configured[field]:
                setattr(self._metadata, field, static_value)

    def _as_nchw(self, image: np.ndarray) -> np.ndarray:
        array = np.asarray(image)
        if array.size == 0:
            raise InferenceError("ONNX inference requires a non-empty image tensor.")
        if array.ndim == 3:
            if array.shape[0] == 3:
                array = array[None, ...]
            elif array.shape[-1] == 3:
                array = np.transpose(array, (2, 0, 1))[None, ...]
        if array.ndim == 4 and array.shape[1] != 3 and array.shape[-1] == 3:
            array = np.transpose(array, (0, 3, 1, 2))
        if array.ndim != 4 or array.shape[0] != 1 or array.shape[1] != 3:
            raise InferenceError(f"Expected one NCHW image tensor, found shape {array.shape}.")
        if (
            array.shape[2] != self._metadata.input_height
            or array.shape[3] != self._metadata.input_width
        ):
            raise InferenceError(
                f"Input tensor shape {array.shape} does not match configured "
                f"{self._metadata.input_height}x{self._metadata.input_width} model input."
            )
        return np.ascontiguousarray(array, dtype=np.float32)

    def predict(self, image: np.ndarray) -> InferenceResult:
        """Run CPU inference and return named raw output tensors."""
        if self._session is None or self._input_name is None:
            raise InferenceError("ONNX model is not loaded.")
        tensor = self._as_nchw(image)
        started = time.perf_counter()
        try:
            raw_list = self._session.run(
                self._output_names,
                {self._input_name: tensor},
            )
        except Exception as exc:
            raise InferenceError(f"ONNX inference failed: {exc}") from exc
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        raw_outputs = dict(zip(self._output_names, raw_list, strict=True))
        return InferenceResult(
            raw_outputs=raw_outputs,
            provider_name=self.name,
            model_id=self._metadata.model_id,
            model_version=self._metadata.model_version,
            inference_time_ms=round(elapsed_ms, 3),
            metadata={"execution_provider": "CPUExecutionProvider"},
        )

    def infer(self, preprocessed: PreprocessedTensor | np.ndarray) -> InferenceResult:
        """Compatibility adapter for the original ``infer`` pipeline API."""
        tensor = (
            preprocessed.tensor if isinstance(preprocessed, PreprocessedTensor) else preprocessed
        )
        return self.predict(tensor)

    def close(self) -> None:
        """Release the ONNX session reference."""
        self._session = None
        self._input_name = None
        self._output_names = []


ONNXInferenceProvider = OnnxObjectDetectionProvider
OnnxInferenceProvider = OnnxObjectDetectionProvider

__all__ = [
    "ONNXInferenceProvider",
    "OnnxInferenceProvider",
    "OnnxObjectDetectionProvider",
]
