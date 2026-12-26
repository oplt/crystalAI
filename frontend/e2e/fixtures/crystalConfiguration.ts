/** Synthetic constant-output ONNX fixture. Never use for production inspection. */
export function constantDetectionModel(): Buffer {
    function varint(value: number): Buffer {
        const bytes: number[] = [];
        do {
            const byte = value & 127;
            value >>>= 7;
            bytes.push(byte | (value ? 128 : 0));
        } while (value);
        return Buffer.from(bytes);
    }
    function field(number: number, value: number | string | Buffer): Buffer {
        if (typeof value === "number") return Buffer.concat([varint(number * 8), varint(value)]);
        const bytes = typeof value === "string" ? Buffer.from(value) : value;
        return Buffer.concat([varint(number * 8 + 2), varint(bytes.length), bytes]);
    }
    function info(name: string, dimensions: number[]): Buffer {
        const shape = Buffer.concat(dimensions.map((dimension) => field(1, field(1, dimension))));
        const tensor = Buffer.concat([field(1, 1), field(2, shape)]);
        return Buffer.concat([field(1, name), field(2, field(1, tensor))]);
    }
    const values = Buffer.alloc(24);
    [8, 8, 56, 56, 0.9, 0].forEach((value, i) => values.writeFloatLE(value, i * 4));
    const tensor = Buffer.concat([
        field(1, 1),
        field(1, 1),
        field(1, 6),
        field(2, 1),
        field(8, "detections"),
        field(9, values),
    ]);
    const graph = Buffer.concat([
        field(2, "synthetic-test-only"),
        field(5, tensor),
        field(11, info("images", [1, 3, 64, 64])),
        field(12, info("detections", [1, 1, 6])),
    ]);
    return Buffer.concat([field(1, 8), field(2, "crystal-e2e-test-only"), field(7, graph), field(8, field(2, 13))]);
}

export const inspectionImage = Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAAAdElEQVRoBdXBAQEAAABAIP6ftkPJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMzJnMwFULoAQbykEYoAAAAASUVORK5CYII=",
    "base64",
);
