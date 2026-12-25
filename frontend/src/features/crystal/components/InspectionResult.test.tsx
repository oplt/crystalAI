import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { InspectionStatusResponse } from "@/lib/generated/types";
import { InspectionResult } from "./InspectionResult";

const status: InspectionStatusResponse = {
    id: "ins-1",
    project_id: "project-1",
    model_version_id: "version-1",
    model_version: "1.0.0",
    status: "COMPLETED",
    decision: "FAIL",
    inference_latency_ms: 42.5,
    end_to_end_latency_ms: 55,
    created_at: "2026-01-01T00:00:00Z",
    evidence: {
        storage_key: "evidence.png",
        original_filename: "evidence.png",
        content_type: "image/png",
        checksum: "abc",
    },
};

describe("InspectionResult", () => {
    it("shows the aggregate decision, defects, latency, and persisted rule outcomes", () => {
        render(
            <InspectionResult
                status={status}
                result={{
                    inspection_id: "ins-1",
                    decision: "FAIL",
                    detections: [{ class_id: 0, class_name: "Scratch", confidence: 0.94, bbox: [1, 2, 30, 40] }],
                    rule_results: [{ rule_type: "max_defects", passed: false, message: "Expected at most 0 defects." }],
                    inference_latency_ms: 42.5,
                    end_to_end_latency_ms: 55,
                }}
            />,
        );

        expect(screen.getByText("FAIL")).toBeInTheDocument();
        expect(screen.getByText("Scratch")).toBeInTheDocument();
        expect(screen.getByText("94%")).toBeInTheDocument();
        expect(screen.getByText("42.5 ms")).toBeInTheDocument();
        expect(screen.getByText("Expected at most 0 defects.")).toBeInTheDocument();
        expect(screen.getByText("Failed")).toBeInTheDocument();
    });

    it("keeps execution errors distinct from a passing or failing inspection", () => {
        render(
            <InspectionResult
                status={{ ...status, status: "FAILED", decision: "ERROR", error_message: "Runtime unavailable" }}
                result={{ inspection_id: "ins-1", decision: "ERROR", detections: [], rule_results: [] }}
            />,
        );

        expect(screen.getByText("ERROR")).toBeInTheDocument();
        expect(screen.getByText("Inspection could not be completed")).toBeInTheDocument();
        expect(screen.getByText("Runtime unavailable")).toBeInTheDocument();
        expect(screen.queryByText("PASS")).not.toBeInTheDocument();
    });
});
