"""Reproduce tiny synthetic A1 graphs without an ONNX package dependency.

These are test programs, never production models or recipe enablement artifacts.
"""

import hashlib
import json
import struct
import zlib
from pathlib import Path


def varint(number: int) -> bytes:
    data = []
    while True:
        data.append((number & 127) | (128 if number > 127 else 0))
        number >>= 7
        if not number:
            return bytes(data)


def field(number: int, value: int | str | bytes) -> bytes:
    if isinstance(value, int):
        return varint(number * 8) + varint(value)
    data = value.encode() if isinstance(value, str) else value
    return varint(number * 8 + 2) + varint(len(data)) + data


def info(name: str, dimensions: list[int]) -> bytes:
    shape = b"".join(field(1, field(1, dimension)) for dimension in dimensions)
    return field(1, name) + field(2, field(1, field(1, 1) + field(2, shape)))


def tensor(name: str, dimensions: list[int], values: list[float], dtype: int = 1) -> bytes:
    code = "f" if dtype == 1 else "q"
    raw = struct.pack(f"<{len(values)}{code}", *values)
    return (
        b"".join(field(1, dimension) for dimension in dimensions)
        + field(2, dtype)
        + field(8, name)
        + field(9, raw)
    )


def node(operator: str, inputs: list[str], output: str) -> bytes:
    return (
        b"".join(field(1, name) for name in inputs)
        + field(2, output)
        + field(4, operator)
    )


def model(
    input_shape: list[int],
    output_name: str,
    output_shape: list[int],
    *,
    nodes: list[bytes] | None = None,
    initializers: list[bytes] | None = None,
) -> bytes:
    graph = field(2, "crystal-a1-synthetic-fixture-v1")
    for initializer in initializers or []:
        graph += field(5, initializer)
    for item in nodes or []:
        graph += field(1, item)
    graph += field(11, info("images", input_shape)) + field(12, info(output_name, output_shape))
    return (
        field(1, 8)
        + field(2, "crystal-test-only")
        + field(7, graph)
        + field(8, field(2, 13))
    )


def png() -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    header = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    pixels = (b"\x00" + bytes([30, 20, 10]) * 8) * 8
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def anomaly_graph(score: float) -> bytes:
    weights = [0.0] * 192
    weights[0] = score / (30 / 255)
    return model(
        [1, 3, 8, 8],
        "score",
        [1, 1],
        nodes=[
            node("Flatten", ["images"], "pixels"),
            node("MatMul", ["pixels", "weights"], "score"),
        ],
        initializers=[tensor("weights", [192, 1], weights)],
    )


def segmentation_graph(layout: str, *, empty: bool = False) -> bytes:
    values = [
        0.1 if empty or x >= 4 else 0.9 for y in range(8) for x in range(8)
    ]
    output_shape = [1, 1, 8, 8] if layout == "NCHW" else [1, 8, 8, 1]
    weights = [0.0] * (192 * 64)
    for index, value in enumerate(values):
        weights[index] = value / (30 / 255)
    return model(
        [1, 3, 8, 8],
        "mask",
        output_shape,
        nodes=[
            node("Flatten", ["images"], "pixels"),
            node("MatMul", ["pixels", "weights"], "flat"),
            node("Reshape", ["flat", "shape"], "mask"),
        ],
        initializers=[
            tensor("weights", [192, 64], weights),
            tensor("shape", [4], output_shape, dtype=7),
        ],
    )


def constant_graph(name: str, dimensions: list[int], values: list[float]) -> bytes:
    return model(
        [1, 3, 8, 8],
        name,
        dimensions,
        initializers=[tensor(name, dimensions, values)],
    )


def main() -> None:
    root = Path(__file__).parent
    image = png()
    (root / "input.png").write_bytes(image)
    files = {
        "anomaly.onnx": anomaly_graph(0.9),
        "anomaly_out_of_bounds.onnx": constant_graph("score", [1, 1], [1.5]),
        "segmentation_nchw.onnx": segmentation_graph("NCHW"),
        "segmentation_nhwc.onnx": segmentation_graph("NHWC"),
        "segmentation_empty.onnx": segmentation_graph("NCHW", empty=True),
    }
    for name, content in files.items():
        (root / name).write_bytes(content)

    common = {
        "mean": [0.0, 0.0, 0.0],
        "std": [255.0, 255.0, 255.0],
    }
    mask = [[1.0 if x < 4 else 0.0 for x in range(8)] for _ in range(8)]
    fixtures = [
        {
            "file": "anomaly.onnx",
            "task": "anomaly",
            "signature": {
                "input_name": "images",
                "output_name": "score",
                "input_shape": [1, 3, 8, 8],
                "output_shape": [1, 1],
                **common,
            },
            "expected": {"score": 0.9},
        },
        {
            "file": "segmentation_nchw.onnx",
            "task": "segmentation",
            "signature": {
                "input_name": "images",
                "output_name": "mask",
                "input_shape": [1, 3, 8, 8],
                "output_shape": [1, 1, 8, 8],
                "mask_layout": "NCHW",
                "mask_threshold": 0.5,
                **common,
            },
            "expected": {"area_px": 32.0, "mask": mask},
        },
        {
            "file": "segmentation_nhwc.onnx",
            "task": "segmentation",
            "signature": {
                "input_name": "images",
                "output_name": "mask",
                "input_shape": [1, 3, 8, 8],
                "output_shape": [1, 8, 8, 1],
                "mask_layout": "NHWC",
                "mask_threshold": 0.5,
                **common,
            },
            "expected": {"area_px": 32.0, "mask": mask},
        },
        {
            "file": "segmentation_empty.onnx",
            "task": "segmentation",
            "signature": {
                "input_name": "images",
                "output_name": "mask",
                "input_shape": [1, 3, 8, 8],
                "output_shape": [1, 1, 8, 8],
                "mask_layout": "NCHW",
                "mask_threshold": 0.5,
                **common,
            },
            "expected": {"area_px": 0.0, "mask": [[0.0] * 8 for _ in range(8)]},
        },
    ]
    for item in fixtures:
        path = root / item["file"]
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        item["sha256"] = checksum
        item["artifact"] = {
            "model_version_id": f"{item['task']}-fixture-v1",
            "model_version": "fixture-v1",
            "checksum": checksum,
            "status": "approved",
            "test_only": True,
        }
    manifest = {
        "fixture_version": "anomaly-segmentation-gold-v1",
        "input": "input.png",
        "input_sha256": hashlib.sha256(image).hexdigest(),
        "fixtures": fixtures,
        "invalid": {
            "out_of_bounds": "anomaly_out_of_bounds.onnx",
            "corrupt": "corrupt.onnx",
        },
    }
    (root / "corrupt.onnx").write_bytes(b"not an ONNX file")
    manifest["invalid"]["corrupt_sha256"] = hashlib.sha256(
        (root / "corrupt.onnx").read_bytes()
    ).hexdigest()
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
