import { describe, expect, it } from "vitest";

import { NAVIGATION_REGISTRY, navigationByGroup } from "./registry";

describe("navigation registry", () => {
    it("keeps the two-level sidebar groups ordered", () => {
        expect(navigationByGroup("workspace").map((item) => item.id)).toEqual(["overview", "crystal"]);
        expect(navigationByGroup("management").map((item) => item.id)).toEqual(["administration"]);
    });

    it("keeps AI Studio as one navigation item with nested-route matching", () => {
        const crystal = NAVIGATION_REGISTRY.find((item) => item.id === "crystal");
        expect(crystal?.children?.map((item) => item.id)).toEqual([
            "live-monitoring",
            "inspections",
            "stations",
            "history",
            "vision-studio",
        ]);
    });

    it("keeps Administration as a single item linking to the admin overview", () => {
        const administration = NAVIGATION_REGISTRY.find((item) => item.id === "administration");
        expect(administration?.children).toBeUndefined();
        expect(administration?.path).toBe("/admin");
        expect(administration?.matchPrefixes).toEqual(["/admin"]);
    });

    it("uses the sidebar label namespace for visible item names", () => {
        const items = NAVIGATION_REGISTRY.flatMap((item) => [item, ...(item.children ?? [])]);

        expect(items.every((item) => item.labelKey.startsWith("sidebar."))).toBe(true);
    });
});
