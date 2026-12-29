import { SectionCard } from "@/components/Section";
import { ReadOnlyTable } from "@/components/ui/ReadOnlyTable";
import type { StageResultContract } from "@/lib/generated/types";

function stageDetectionOutputs(stage: StageResultContract): string[] {
    if (stage.provider !== "anomaly" && stage.provider !== "segmentation") return [];
    return (stage.detections ?? []).flatMap((detection) => {
        const values: string[] = [];
        if (detection.anomaly_score !== undefined && detection.anomaly_score !== null) {
            values.push(`anomaly score ${detection.anomaly_score}`);
        }
        if (detection.heatmap) values.push(`heatmap ${detection.heatmap.length} rows`);
        if (detection.mask) values.push(`mask ${detection.mask.length} rows`);
        if (detection.measurements && Object.keys(detection.measurements).length) {
            values.push(
                Object.entries(detection.measurements)
                    .map(([name, value]) => `${name}: ${value}`)
                    .join(", "),
            );
        }
        if (detection.text) {
            values.push(
                `OCR ${detection.text}${detection.text_confidence !== undefined && detection.text_confidence !== null ? ` (${detection.text_confidence})` : ""}`,
            );
        }
        return values;
    });
}

function StageOutputs({ stages }: { stages: readonly StageResultContract[] }) {
    const rows = stages.map((stage, index) => {
        const outputs = [
            ...stageDetectionOutputs(stage),
            ...(stage.measurements ?? []).map(
                (measurement) => `${measurement.method || "measurement"}: ${measurement.value ?? "—"}`,
            ),
            ...(stage.ocr ?? []).map(
                (output) =>
                    `OCR ${output.text || "text"}${output.confidence !== undefined ? ` (${output.confidence})` : ""}`,
            ),
        ];
        const lineage = [
            ...(stage.artifacts ?? []).map((artifact) => `artifact:${artifact.model_version_id}`),
            ...(stage.calibrations ?? []).map((calibration) => `calibration:${calibration.calibration_version_id}`),
        ];
        if (!lineage.length && stage.model_version_id) lineage.push(`model:${stage.model_version_id}`);
        return {
            key: String(index),
            stage: stage.provider,
            output: outputs.join("; ") || "No detailed outputs",
            lineage: lineage.join("; ") || "—",
        };
    });

    return (
        <ReadOnlyTable
            ariaLabel="Stage outputs"
            columns={[
                { key: "stage", label: "Stage" },
                { key: "output", label: "Output" },
                { key: "lineage", label: "Lineage" },
            ]}
            rows={rows}
            renderCell={(row, column) => String((row as Record<string, string>)[column.key] ?? "—")}
        />
    );
}

export function StageResultsSection({ stages }: { stages: readonly StageResultContract[] }) {
    if (!stages.length) return null;
    return (
        <SectionCard
            descriptionAsTooltip
            title="Stage outputs"
            description="Typed outputs and immutable references from each admitted recipe stage."
        >
            <StageOutputs stages={stages} />
        </SectionCard>
    );
}
