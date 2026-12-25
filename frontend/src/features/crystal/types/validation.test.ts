import { describe, expect, it } from "vitest";
import { createRuleDraft, rulesFromDrafts } from "./validation";

describe("inspection rule validation", () => {
    it("requires expected_count for object_count rules", () => {
        const result = rulesFromDrafts([createRuleDraft("object_count")]);
        expect(result.error).toContain("Expected count is required");
    });

    it("requires max_count for max_defects rules and preserves zero counts", () => {
        expect(rulesFromDrafts([createRuleDraft("max_defects")]).error).toContain("Maximum count is required");
        const result = rulesFromDrafts([{ ...createRuleDraft("object_count"), expected_count: "0" }]);
        expect(result.rules?.[0].expected_count).toBe(0);
    });

    it("accepts all five supported rule types", () => {
        const drafts = [
            createRuleDraft("object_presence"),
            createRuleDraft("object_absence"),
            { ...createRuleDraft("object_count"), expected_count: "2" },
            createRuleDraft("confidence_threshold"),
            { ...createRuleDraft("max_defects"), max_count: "3" },
        ];
        const result = rulesFromDrafts(drafts);
        expect(result.rules?.map((rule) => rule.rule_type)).toEqual([
            "object_presence",
            "object_absence",
            "object_count",
            "confidence_threshold",
            "max_defects",
        ]);
    });
});
