import { describe, expect, it } from "vitest";
import { queryKeys } from "@/lib/queryKeys";
import { ROUTES } from "@/lib/routePaths";

describe("Crystal camera contracts", () => {
    it("exposes management and live-inspection deep links", () => {
        expect(ROUTES.crystalCameras).toBe("/crystal/cameras");
        expect(ROUTES.crystalCamera).toBe("/crystal/cameras/:cameraId");
    });

    it("keys camera queries by camera ID", () => {
        expect(queryKeys.crystal.camerasAll).toEqual(["crystal", "cameras"]);
        expect(queryKeys.crystal.camera("camera-1")).toEqual(["crystal", "camera", "camera-1"]);
        expect(queryKeys.crystal.cameraHealth("camera-1")).toEqual(["crystal", "camera-health", "camera-1"]);
        expect(queryKeys.crystal.cameraPreview("camera-1")).toEqual(["crystal", "camera-preview", "camera-1"]);
    });
});
