import { z } from "zod";
import type { CrystalInspectionRule, CrystalInspectionRuleType } from "@/api/crystal";
import type { CrystalInspectionRuleDraft, CrystalInspectionRuleDraftResult } from "./index";

const ruleTypes: readonly CrystalInspectionRuleType[] = [
    "object_presence",
    "object_absence",
    "object_count",
    "confidence_threshold",
    "max_defects",
    "anomaly_threshold",
    "mask_area_limit",
    "dimension_tolerance",
    "text_validation",
];

function optionalCount(value: unknown) {
    return value === "" || value == null ? undefined : Number(value);
}

function optionalNumber(value: unknown) {
    return value === "" || value == null ? undefined : Number(value);
}

const ruleSchema = z
    .object({
        rule_type: z.enum(ruleTypes),
        label: z.string().max(255).nullable(),
        min_confidence: z.preprocess((value) => (value === "" ? 0.25 : Number(value)), z.number().min(0).max(1)),
        expected_count: z.preprocess(optionalCount, z.number().int().min(0).optional()),
        max_count: z.preprocess(optionalCount, z.number().int().min(0).optional()),
        decision_on_fail: z.enum(["FAIL", "REVIEW"]),
        max_anomaly_score: z.preprocess(optionalNumber, z.number().min(0).optional()),
        max_mask_area_px: z.preprocess(optionalNumber, z.number().min(0).optional()),
        measurement_name: z.string().max(128).nullable().optional().default(null),
        nominal: z.preprocess(optionalNumber, z.number().optional()),
        tolerance: z.preprocess(optionalNumber, z.number().min(0).optional()),
        expected_text: z.string().max(1024).nullable().optional().default(null),
        text_pattern: z.string().max(1024).nullable().optional().default(null),
    })
    .superRefine((rule, context) => {
        if (rule.rule_type === "object_count" && rule.expected_count === undefined) {
            context.addIssue({ code: "custom", path: ["expected_count"], message: "Expected count is required." });
        }
        if (rule.rule_type === "max_defects" && rule.max_count === undefined) {
            context.addIssue({ code: "custom", path: ["max_count"], message: "Maximum count is required." });
        }
    });

const rulesSchema = z.array(ruleSchema).max(20, "At most 20 inspection rules are allowed.");

export function createRuleDraft(ruleType: CrystalInspectionRuleType = "object_presence"): CrystalInspectionRuleDraft {
    return {
        rule_type: ruleType,
        label: "",
        min_confidence: "0.25",
        expected_count: "",
        max_count: "",
        decision_on_fail: "FAIL",
        max_anomaly_score: "",
        max_mask_area_px: "",
        measurement_name: "",
        nominal: "",
        tolerance: "",
        expected_text: "",
        text_pattern: "",
    };
}

export function rulesFromDrafts(drafts: readonly CrystalInspectionRuleDraft[]): CrystalInspectionRuleDraftResult {
    const input = drafts.map((draft) => ({
        ...draft,
        label: draft.label.trim() || null,
    }));
    const parsed = rulesSchema.safeParse(input);
    if (!parsed.success) {
        return {
            error: parsed.error.issues
                .map((issue) => `${issue.path.join(".") || "rules"}: ${issue.message}`)
                .join("; "),
        };
    }
    const rules: CrystalInspectionRule[] = parsed.data.map((rule) => ({
        rule_type: rule.rule_type,
        label: rule.label,
        min_confidence: rule.min_confidence,
        expected_count: rule.expected_count,
        max_count: rule.max_count,
        decision_on_fail: rule.decision_on_fail,
        max_anomaly_score: rule.max_anomaly_score,
        max_mask_area_px: rule.max_mask_area_px,
        measurement_name: rule.measurement_name?.trim() || null,
        nominal: rule.nominal,
        tolerance: rule.tolerance,
        expected_text: rule.expected_text?.trim() || null,
        text_pattern: rule.text_pattern?.trim() || null,
    }));
    return { rules };
}
