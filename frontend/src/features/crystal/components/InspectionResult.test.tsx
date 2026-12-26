import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { InspectionResultResponse, InspectionStatusResponse } from "@/lib/generated/types";
import { InspectionResult } from "./InspectionResult";

const status: InspectionStatusResponse = {
    id: "inspection-1",
    model_version_id: "model-1",
    status: "COMPLETED",
    decision: "PASS",
    evidence: { storage_key: "image-key", checksum: "checksum" },
    created_at: "2026-01-01T00:00:00Z",
};

function result(overrides: Partial<InspectionResultResponse> = {}): InspectionResultResponse {
    return {
        inspection_id: "inspection-1",
        decision: "PASS",
        ...overrides,
    };
}

describe("InspectionResult stage outputs", () => {
    it("renders typed outputs and references for every supported provider", () => {
        render(
            <InspectionResult
                status={status}
                result={result({
                    stage_results: [
                        {
                            provider: "anomaly",
                            detections: [
                                {
                                    class_id: 0,
                                    class_name: "anomaly",
                                    confidence: 0.9,
                                    bbox: [0, 0, 8, 8],
                                    anomaly_score: 0.9,
                                },
                            ],
                        },
                        {
                            provider: "segmentation",
                            detections: [
                                {
                                    class_id: 1,
                                    class_name: "defect",
                                    confidence: 0.8,
                                    bbox: [1, 1, 4, 4],
                                    mask: [
                                        [0, 1],
                                        [1, 0],
                                    ],
                                },
                            ],
                        },
                        {
                            provider: "measurement",
                            measurements: [{ method: "edge", value: 12.5 }],
                            calibrations: [
                                {
                                    calibration_version_id: "cal-1",
                                    calibration_checksum: "c".repeat(64),
                                },
                            ],
                        },
                        {
                            provider: "ocr",
                            ocr: [{ text: "label", confidence: 0.98 }],
                        },
                    ],
                })}
            />,
        );

        const table = screen.getByRole("table", { name: "Stage outputs" });
        expect(within(table).getByText(/anomaly score 0.9/)).toBeInTheDocument();
        expect(within(table).getByText(/mask 2 rows/)).toBeInTheDocument();
        expect(within(table).getByText(/edge: 12.5/)).toBeInTheDocument();
        expect(within(table).getByText(/OCR label \(0.98\)/)).toBeInTheDocument();
        expect(within(table).getByText(/calibration:cal-1/)).toBeInTheDocument();
    });

    it("uses lineage stages when the legacy stage_results list is empty", () => {
        render(
            <InspectionResult
                status={status}
                result={result({
                    stage_results: [],
                    lineage: {
                        stages: [
                            {
                                provider: "measurement",
                                measurements: [{ method: "width", value: 4 }],
                            },
                        ],
                    },
                })}
            />,
        );

        expect(screen.getByRole("table", { name: "Stage outputs" })).toHaveTextContent("width: 4");
    });

    it.each([undefined, {}])("keeps legacy empty lineage readable: %s", (lineage) => {
        render(<InspectionResult status={status} result={result({ lineage, detections: [], stage_results: [] })} />);

        expect(screen.queryByRole("table", { name: "Stage outputs" })).not.toBeInTheDocument();
        expect(screen.getByText("No rule outcomes were returned.")).toBeInTheDocument();
    });

    it("retains the legacy detection fallback without stage records", () => {
        render(
            <InspectionResult
                status={status}
                result={result({
                    detections: [
                        {
                            class_id: 0,
                            class_name: "label",
                            confidence: 0.9,
                            bbox: [0, 0, 8, 8],
                            text: "legacy text",
                            text_confidence: 0.75,
                        },
                    ],
                })}
            />,
        );

        expect(screen.getByRole("table", { name: "Advanced vision results" })).toHaveTextContent("legacy text");
    });
});
