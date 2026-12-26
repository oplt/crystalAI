"""Real Tesseract OCR execution with bounded subprocess and TSV validation."""

import csv
import io
import math
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator

from crystal_runtime.contracts import BoundingBox, Detection
from crystal_runtime.exceptions import OCRError

_LANGUAGE = re.compile(r"^[A-Za-z0-9_+-]+$")
_REQUIRED_TSV_COLUMNS = {
    "level",
    "page_num",
    "block_num",
    "par_num",
    "line_num",
    "word_num",
    "left",
    "top",
    "width",
    "height",
    "conf",
    "text",
}


class OCRSettings(BaseModel):
    """Bounded Tesseract executable and confidence configuration."""

    model_config = ConfigDict(extra="forbid")

    executable: str = Field(default="tesseract", min_length=1, max_length=512)
    language: str = Field(default="eng", min_length=1, max_length=64, pattern=_LANGUAGE)
    timeout_seconds: float = Field(default=10.0, gt=0, le=60, allow_inf_nan=False)
    confidence_threshold: float = Field(default=0.6, ge=0, le=1, allow_inf_nan=False)
    max_image_bytes: int = Field(default=10 * 1024 * 1024, gt=0, le=50 * 1024 * 1024)
    max_output_bytes: int = Field(default=4 * 1024 * 1024, gt=0, le=16 * 1024 * 1024)

    @field_validator("executable")
    @classmethod
    def _safe_executable(cls, value: str) -> str:
        if any(character in value for character in ("\x00", "\n", "\r")):
            raise ValueError("Tesseract executable contains an invalid character.")
        return value


class OCRWord(BaseModel):
    """One recognized word and its Tesseract confidence/geometry."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1024)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    bbox: list[float] = Field(min_length=4, max_length=4)
    page_num: int = Field(default=0, ge=0)
    block_num: int = Field(default=0, ge=0)
    par_num: int = Field(default=0, ge=0)
    line_num: int = Field(default=0, ge=0)

    @field_validator("bbox")
    @classmethod
    def _finite_bbox(cls, value: list[float]) -> list[float]:
        if not all(math.isfinite(item) for item in value):
            raise ValueError("OCR word coordinates must be finite.")
        return value


class OCRResult(BaseModel):
    """Structured OCR output; low-confidence text is explicitly unaccepted."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=16 * 1024)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    engine: Literal["tesseract"] = "tesseract"
    engine_version: str = Field(min_length=1, max_length=256)
    language: str
    words: list[OCRWord] = Field(default_factory=list, max_length=10000)
    accepted: bool
    confidence_threshold: float = Field(ge=0, le=1)

    def to_detection(self, image: np.ndarray) -> Detection:
        """Convert to the existing detection contract without hiding confidence."""

        array = np.asarray(image)
        height, width = array.shape[:2]
        return Detection(
            class_id=0,
            class_name="ocr",
            confidence=self.confidence,
            bbox=BoundingBox(x1=0, y1=0, x2=width, y2=height),
            text=self.text if self.accepted and self.text else None,
            text_confidence=self.confidence,
        )


class OCRProvider:
    """Execute Tesseract without a shell and parse its structured TSV output."""

    name = "ocr"

    def __init__(self, settings: OCRSettings | None = None) -> None:
        self._settings = settings or OCRSettings()
        self._engine_version_cache: str | None = None

    def load(self, _model_path: str | None = None) -> None:
        """OCR uses the configured system engine, not an ONNX artifact."""

    def close(self) -> None:
        """No persistent subprocess or model resources are held."""

    def probe(self):
        """Return engine availability with an explicit unavailable reason."""
        from crystal_runtime.capabilities import probe_ocr

        return probe_ocr(self._settings)

    def _run(self, command: list[str], *, timeout: float) -> subprocess.CompletedProcess:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                timeout=timeout,
                check=False,
                shell=False,
                text=True,
            )
        except subprocess.TimeoutExpired as exc:
            raise OCRError("Tesseract execution exceeded its timeout.") from exc
        except FileNotFoundError as exc:
            raise OCRError(
                "OCR engine unavailable: Tesseract executable "
                f"'{self._settings.executable}' was not found."
            ) from exc
        except OSError as exc:
            raise OCRError(
                "OCR engine unavailable: could not execute Tesseract "
                f"'{self._settings.executable}': {exc}"
            ) from exc
        output_size = len((completed.stdout or "").encode("utf-8"))
        if output_size > self._settings.max_output_bytes:
            raise OCRError("Tesseract output exceeds the configured size limit.")
        return completed

    def _engine_version(self) -> str:
        if self._engine_version_cache is not None:
            return self._engine_version_cache
        completed = self._run(
            [self._settings.executable, "--version"],
            timeout=min(self._settings.timeout_seconds, 10.0),
        )
        if completed.returncode != 0:
            detail = (completed.stderr or "").strip()[:200]
            message = "Tesseract version query failed."
            if detail:
                message = f"{message} {detail}"
            raise OCRError(message)
        first_line = (completed.stdout or "").strip().splitlines()
        if not first_line or not first_line[0].strip():
            raise OCRError("Tesseract returned no engine version.")
        self._engine_version_cache = first_line[0].strip()[:256]
        return self._engine_version_cache

    @staticmethod
    def _encode_image(image: np.ndarray, max_bytes: int) -> bytes:
        if image is None:
            raise OCRError("OCR image is missing or corrupt.")
        array = np.asarray(image)
        if array.size == 0 or array.ndim not in {2, 3}:
            raise OCRError("OCR image is empty or has an unsupported shape.")
        if array.ndim == 3 and array.shape[2] not in {1, 3, 4}:
            raise OCRError("OCR image has an unsupported channel count.")
        if not np.issubdtype(array.dtype, np.number) or not np.isfinite(array).all():
            raise OCRError("OCR image must contain finite numeric pixels.")
        try:
            encoded, buffer = cv2.imencode(".png", np.ascontiguousarray(array))
        except cv2.error as exc:
            raise OCRError(f"Could not encode OCR image: {exc}") from exc
        if not encoded:
            raise OCRError("Could not encode OCR image.")
        content = buffer.tobytes()
        if len(content) > max_bytes:
            raise OCRError("OCR image exceeds the configured input size limit.")
        return content

    def _parse_tsv(self, output: str) -> tuple[str, list[OCRWord]]:
        if not output.strip():
            raise OCRError("Tesseract returned empty structured output.")
        reader = csv.DictReader(io.StringIO(output), delimiter="\t")
        if reader.fieldnames is None or not _REQUIRED_TSV_COLUMNS.issubset(reader.fieldnames):
            raise OCRError("Tesseract output is missing required TSV columns.")
        words: list[OCRWord] = []
        try:
            for row in reader:
                if None in row:
                    raise OCRError("Tesseract TSV contains a malformed row.")
                if row.get("level") != "5":
                    continue
                text = (row.get("text") or "").strip()
                if not text:
                    continue
                confidence = float(row["conf"])
                if not math.isfinite(confidence) or not 0 <= confidence <= 100:
                    raise OCRError("Tesseract returned an invalid word confidence.")
                coordinates = [float(row[key]) for key in ("left", "top", "width", "height")]
                if not all(math.isfinite(value) for value in coordinates):
                    raise OCRError("Tesseract returned invalid word coordinates.")
                words.append(
                    OCRWord(
                        text=text,
                        confidence=confidence / 100.0,
                        bbox=coordinates,
                        page_num=int(row["page_num"]),
                        block_num=int(row["block_num"]),
                        par_num=int(row["par_num"]),
                        line_num=int(row["line_num"]),
                    )
                )
        except (KeyError, TypeError, ValueError) as exc:
            raise OCRError("Tesseract TSV contains an invalid word row.") from exc
        if not words:
            return "", []
        lines: dict[tuple[int, int, int, int], list[str]] = {}
        for word in words:
            key = (word.page_num, word.block_num, word.par_num, word.line_num)
            lines.setdefault(key, []).append(word.text)
        return "\n".join(" ".join(line) for line in lines.values()), words

    def predict(self, image: np.ndarray) -> OCRResult:
        content = self._encode_image(image, self._settings.max_image_bytes)
        engine_version = self._engine_version()
        with tempfile.TemporaryDirectory(prefix="crystal-ocr-") as directory:
            image_path = Path(directory) / "input.png"
            image_path.write_bytes(content)
            completed = self._run(
                [
                    self._settings.executable,
                    str(image_path),
                    "stdout",
                    "-l",
                    self._settings.language,
                    "tsv",
                ],
                timeout=self._settings.timeout_seconds,
            )
        if completed.returncode != 0:
            detail = (completed.stderr or "Tesseract execution failed").strip()[:500]
            raise OCRError(detail)
        text, words = self._parse_tsv(completed.stdout or "")
        confidence = sum(word.confidence for word in words) / len(words) if words else 0.0
        threshold = self._settings.confidence_threshold
        accepted = (
            bool(text)
            and confidence >= threshold
            and all(word.confidence >= threshold for word in words)
        )
        return OCRResult(
            text=text,
            confidence=confidence,
            engine_version=engine_version,
            language=self._settings.language,
            words=words,
            accepted=accepted,
            confidence_threshold=threshold,
        )


__all__ = ["OCRProvider", "OCRResult", "OCRSettings", "OCRWord"]
