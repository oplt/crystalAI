import { describe, expect, it } from "vitest";
import { queryKeys } from "@/lib/queryKeys";
import { ROUTES } from "@/lib/routePaths";

describe("Crystal camera contracts", () => {
    it("exposes management and live-inspection deep links", () => {
        expect(ROUTES.crystalCameras).toBe("/crystal/cameras");
        expect(ROUTES.crystalCamera).toBe("/crystal/cameras/:cameraId");
    });

    it("scopes camera queries to the selected project", () => {
        expect(queryKeys.crystal.cameras("project-1")).toEqual(["crystal", "cameras", "project-1"]);
        expect(queryKeys.crystal.camera("project-1", "camera-1")).toEqual([
            "crystal",
            "camera",
            "project-1",
            "camera-1",
        ]);
        expect(queryKeys.crystal.cameraHealth("project-1", "camera-1")).toEqual([
            "crystal",
            "camera-health",
            "project-1",
            "camera-1",
        ]);
        expect(queryKeys.crystal.cameraPreview("project-1", "camera-1")).toEqual([
            "crystal",
            "camera-preview",
            "project-1",
            "camera-1",
        ]);
    });
});
