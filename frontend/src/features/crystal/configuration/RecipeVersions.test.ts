import { describe, expect, it } from "vitest";
import { classificationNames } from "./recipeVersionRules";

describe("classificationNames", () => {
    it("uses metadata class names when supplied", () => {
        expect(classificationNames({ class_names: ["good", "scratch"] })).toEqual([
            "good",
            "scratch",
        ]);
    });

    it("builds stable labels when the validated signature has no class names", () => {
        expect(classificationNames({ class_names: [], num_classes: 3 })).toEqual([
            "class_0",
            "class_1",
            "class_2",
        ]);
    });
});
