import { describe, expect, it } from "vitest";
import { PreviewFrameDecoder } from "./previewFrames";

const jpeg = new Uint8Array([255, 216, 255, 1, 255, 217]);

function packet(frame = jpeg): Uint8Array {
    const result = new Uint8Array(4 + frame.length);
    new DataView(result.buffer).setUint32(0, frame.length);
    result.set(frame, 4);
    return result;
}

describe("live camera frame decoding", () => {
    it("accepts fragmented headers, frames, and multiple frames in one chunk", () => {
        const frames: Blob[] = [];
        const decoder = new PreviewFrameDecoder((frame) => frames.push(frame));
        const first = packet();
        for (const byte of first) decoder.push(new Uint8Array([byte]));
        const combined = new Uint8Array(first.length * 2);
        combined.set(first);
        combined.set(first, first.length);
        decoder.push(combined);
        decoder.finish();
        expect(frames).toHaveLength(3);
        expect(frames.every((frame) => frame.size === jpeg.length && frame.type === "image/jpeg")).toBe(true);
    });

    it.each([0, 4, 2 * 1024 * 1024 + 1, 0xffffffff])("rejects unsafe length %s before allocation", (length) => {
        const header = new Uint8Array(4);
        new DataView(header.buffer).setUint32(0, length);
        expect(() => new PreviewFrameDecoder(() => undefined).push(header)).toThrow("frame size");
    });

    it("rejects invalid JPEG data and truncated streams", () => {
        const decoder = new PreviewFrameDecoder(() => undefined);
        expect(() => decoder.push(packet(new Uint8Array(6)))).toThrow("invalid JPEG");
        const truncated = new PreviewFrameDecoder(() => undefined);
        truncated.push(packet().subarray(0, 5));
        expect(() => truncated.finish()).toThrow("ended during a frame");
    });
});
