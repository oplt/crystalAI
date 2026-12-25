import type {
    CrystalInspectionRule,
    CrystalInspectionRuleType,
    CrystalModel,
    CrystalModelVersion,
} from "@/api/crystal";

export type {
    CrystalInspectionCreateInput,
    CrystalInspectionDecision,
    CrystalInspectionHistory,
    CrystalInspectionRule,
    CrystalInspectionRuleType,
    CrystalInspectionResult,
    CrystalInspectionStatus,
    CrystalModel,
    CrystalModelVersion,
} from "@/api/crystal";
export type {
    InspectionDecision,
    InspectionEvidence,
    InspectionResultResponse,
    InspectionStatusResponse,
    RuleResultContract,
    RuntimeDetection,
} from "@/lib/generated/types";

export type CrystalApprovedVersion = {
    model: CrystalModel;
    version: CrystalModelVersion;
};

/** String-valued form state keeps empty numeric fields distinguishable from zero. */
export type CrystalInspectionRuleDraft = {
    rule_type: CrystalInspectionRuleType;
    label: string;
    min_confidence: string;
    expected_count: string;
    max_count: string;
    decision_on_fail: "FAIL" | "REVIEW";
    max_anomaly_score?: string;
    max_mask_area_px?: string;
    measurement_name?: string;
    nominal?: string;
    tolerance?: string;
    expected_text?: string;
    text_pattern?: string;
};

export type CrystalInspectionRuleDraftResult =
    | {
          rules: CrystalInspectionRule[];
          error?: never;
      }
    | {
          rules?: never;
          error: string;
      };
