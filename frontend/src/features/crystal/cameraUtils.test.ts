import { describe, expect, it } from "vitest";
import { cameraPollInterval, parseCameraSource } from "./cameraUtils";

describe("camera source configuration", () => {
    it("builds the runtime config for each acquisition source", () => {
        expect(parseCameraSource("mp4", { path: "  line-1.mp4  " })).toEqual({ path: "line-1.mp4" });
        expect(parseCameraSource("usb", { device: "2" })).toEqual({ device: 2 });
        expect(parseCameraSource("usb", { device: "/dev/video0" })).toEqual({ device: "/dev/video0" });
        expect(parseCameraSource("rtsp", { url: "rtsp://camera.local/live" })).toEqual({
            url: "rtsp://camera.local/live",
        });
    });

    it("rejects missing sources and non-RTSP URLs before submission", () => {
        expect(() => parseCameraSource("mp4", { path: " " })).toThrow("MP4 path is required.");
        expect(() => parseCameraSource("rtsp", { url: "https://camera.local/live" })).toThrow(
            "RTSP URL must use rtsp:// or rtsps://.",
        );
    });
});

describe("camera live inspection helpers", () => {
    it("polls active cameras but stops inactive cameras", () => {
        expect(cameraPollInterval("active")).toBe(5000);
        expect(cameraPollInterval("offline")).toBe(5000);
        expect(cameraPollInterval("inactive")).toBe(false);
    });
});
