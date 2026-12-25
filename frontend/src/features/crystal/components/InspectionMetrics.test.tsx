import { describe, expect, it } from "vitest";
import type { InspectionStatusResponse } from "@/lib/generated/types";
import { summarizeInspections } from "./inspectionMetrics";

function inspection(
    id: string,
    decision: InspectionStatusResponse["decision"],
    latency?: number,
): InspectionStatusResponse {
    return {
        id,
        project_id: "project-1",
        model_version_id: "version-1",
        status: decision ? "COMPLETED" : "QUEUED",
        decision,
        inference_latency_ms: latency,
        created_at: "2026-01-01T00:00:00Z",
        evidence: { storage_key: `${id}.png`, checksum: "abc" },
    };
}

describe("summarizeInspections", () => {
    it("derives metrics only from the supplied inspection records", () => {
        expect(
            summarizeInspections([
                inspection("1", "PASS", 10),
                inspection("2", "PASS", 20),
                inspection("3", "FAIL", 30),
                inspection("4", "REVIEW"),
                inspection("5", "ERROR"),
                inspection("6", null),
            ]),
        ).toEqual({
            total: 6,
            passed: 2,
            failed: 1,
            review: 1,
            errors: 1,
            active: 1,
            averageInferenceMs: 20,
        });
    });

    it("returns an empty summary without inventing metrics", () => {
        expect(summarizeInspections([])).toEqual({
            total: 0,
            passed: 0,
            failed: 0,
            review: 0,
            errors: 0,
            active: 0,
            averageInferenceMs: null,
        });
    });
});
