"""Convert one trusted Ultralytics YOLO checkpoint to ONNX in the worker environment."""

from __future__ import annotations

import os
import resource
import shutil
import sys
from pathlib import Path


def _set_limits() -> None:
    cpu_seconds = int(os.environ["CRYSTAL_CONVERSION_CPU_SECONDS"])
    max_bytes = int(os.environ["CRYSTAL_CONVERSION_MAX_BYTES"])
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (max_bytes, max_bytes))


def main() -> int:
    _set_limits()
    checkpoint_path = Path(sys.argv[1]).resolve()
    output_path = Path(sys.argv[2]).resolve()
    task = sys.argv[3]
    from ultralytics import YOLO  # noqa: PLC0415 - set resource limits before loading PyTorch

    model = YOLO(str(checkpoint_path), task=task)
    exported = Path(
        model.export(
            format="onnx",
            imgsz=640,
            simplify=False,
            dynamic=False,
            device="cpu",
        )
    ).resolve()
    if checkpoint_path.parent not in exported.parents or not exported.is_file():
        raise RuntimeError("YOLO export returned an invalid output path.")
    if output_path.parent != checkpoint_path.parent:
        raise RuntimeError("YOLO output path must remain inside the temporary directory.")
    shutil.copyfile(exported, output_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
