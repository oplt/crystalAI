import { describe, expect, it } from "vitest";
import preview from "../../.storybook/preview";
import { handlers } from "./handlers";

describe("Storybook API fixtures", () => {
    it("wires the retained identity handler through the preview", () => {
        expect(preview.parameters).toMatchObject({ msw: { handlers } });
        expect(handlers.map((handler) => handler.info.path)).toEqual(["*/api/v1/auth/me"]);
    });
});
