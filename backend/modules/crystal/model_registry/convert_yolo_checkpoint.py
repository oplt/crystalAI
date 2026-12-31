"""Convert one untrusted Ultralytics YOLO checkpoint to ONNX in the worker environment."""

from __future__ import annotations

import json
import os
import resource
import shutil
import sys
from pathlib import Path


def _set_limits() -> None:
    cpu_seconds = int(os.environ["CRYSTAL_CONVERSION_CPU_SECONDS"])
    max_bytes = int(os.environ["CRYSTAL_CONVERSION_MAX_BYTES"])
    resource.setrlimit(resource.RLIMIT_AS, (16 * 1024**3, 16 * 1024**3))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (max_bytes, max_bytes))


def main() -> int:
    _set_limits()
    checkpoint_path = Path(sys.argv[1]).resolve()
    output_path = Path(sys.argv[2]).resolve()
    task = sys.argv[3]
    from ultralytics import YOLO  # noqa: PLC0415 - set resource limits before loading PyTorch

    model = YOLO(str(checkpoint_path), task=task)
    if model.task != task:
        raise ValueError("Checkpoint task differs from the requested task.")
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
    import torch  # noqa: PLC0415 - inspect only within sandbox
    import ultralytics  # noqa: PLC0415 - inspect only within sandbox

    (output_path.parent / "inspection.json").write_text(
        json.dumps(
            {
                "task": model.task,
                "family": type(model.model).__name__,
                "class_names": [model.names[index] for index in range(len(model.names))],
                "architecture": getattr(model.model, "yaml", {}).get("yaml_file"),
                "scale": getattr(model.model, "yaml", {}).get("scale"),
                "framework_versions": {
                    "torch": torch.__version__,
                    "ultralytics": ultralytics.__version__,
                },
                "inspection_status": "converted_and_validated",
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
