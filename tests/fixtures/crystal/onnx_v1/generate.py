"""Reproduce tiny, synthetic ONNX fixtures without an ONNX package dependency.

These graphs are test programs, never trained inspection models.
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


def tensor(
    name: str, dimensions: list[int], values: list[float], dtype: int = 1
) -> bytes:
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
    values: list[float], dimensions: list[int], *, input_dependent: bool = False
) -> bytes:
    graph = field(2, "crystal-synthetic-fixture-v1")
    if input_dependent:
        weights = [0.0] * (192 * 6)
        weights[(3 * 8 + 3) * 6 + 4] = 0.9 / (30 / 255)
        graph += field(5, tensor("weights", [192, 6], weights))
        graph += field(5, tensor("bias", [6], [2, 3, 6, 5, 0, 0]))
        graph += field(5, tensor("shape", [3], [1, 1, 6], dtype=7))
        for operator, inputs, output in [
            ("Flatten", ["images"], "pixels"),
            ("MatMul", ["pixels", "weights"], "score"),
            ("Add", ["score", "bias"], "flat"),
            ("Reshape", ["flat", "shape"], "detections"),
        ]:
            graph += field(1, node(operator, inputs, output))
    else:
        graph += field(5, tensor("detections", dimensions, values))
    graph += field(11, info("images", [1, 3, 8, 8])) + field(
        12, info("detections", dimensions)
    )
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

    header = struct.pack(">IIBBBBB", 8, 4, 8, 2, 0, 0, 0)
    pixels = (b"\x00" + bytes([30, 20, 10]) * 8) * 4
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def main() -> None:
    root = Path(__file__).parent
    root.joinpath("input.png").write_bytes(png())
    first = {"class_id": 0, "confidence": 0.9, "bbox": [2, 1, 6, 3]}
    last = {"class_id": 1, "confidence": 0.7, "bbox": [0, 0, 8, 4]}
    fixtures = []
    for format_name in ("yolo_v8", "yolo_v5"):
        for layout in ("chw", "hwc"):
            rows = [
                [4, 4, 4, 2, 0.9, 0.1],
                [4, 4, 4, 2, 0.8, 0.2],
                [4, 4, 12, 6, 0.1, 0.7],
            ]
            if format_name == "yolo_v5":
                rows = [row[:4] + [1.0] + row[4:] for row in rows]
            channels = len(rows[0])
            values = [
                value
                for row in (list(zip(*rows)) if layout == "chw" else rows)
                for value in row
            ]
            dimensions = [1, channels, 3] if layout == "chw" else [1, 3, channels]
            name = f"{format_name}_{layout}.onnx"
            root.joinpath(name).write_bytes(model(values, dimensions))
            fixtures.append(
                {
                    "file": name,
                    "metadata": {
                        "output_format": format_name,
                        "output_layout": layout,
                        "class_names": ["dent", "scratch"],
                    },
                    "detections": [first, last],
                }
            )
    for name, values, dimensions, expected, dependent in [
        ("rgb_probe.onnx", [], [1, 1, 6], [first], True),
        ("empty.onnx", [], [1, 0, 6], [], False),
        (
            "nms_free.onnx",
            [2, 3, 6, 5, 0.9, 0, 2, 3, 6, 5, 0.8, 0, -2, 1, 10, 7, 0.7, 1],
            [1, 3, 6],
            [first, {**first, "confidence": 0.8}, last],
            False,
        ),
    ]:
        root.joinpath(name).write_bytes(
            model(values, dimensions, input_dependent=dependent)
        )
        fixtures.append(
            {
                "file": name,
                "metadata": {
                    "output_format": "nms_free",
                    "class_names": ["dent", "scratch"],
                },
                "detections": expected,
            }
        )
    for item in fixtures:
        item["sha256"] = hashlib.sha256(
            root.joinpath(item["file"]).read_bytes()
        ).hexdigest()
    root.joinpath("manifest.json").write_text(
        json.dumps(
            {
                "version": 1,
                "input": "input.png",
                "input_sha256": hashlib.sha256(png()).hexdigest(),
                "fixtures": fixtures,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
