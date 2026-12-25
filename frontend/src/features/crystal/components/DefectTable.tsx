import { ScanSearch } from "lucide-react";
import { EmptyState } from "@/components/Feedback";
import { ReadOnlyTable, type ReadOnlyTableColumn } from "@/components/ui/ReadOnlyTable";
import type { RuntimeDetection } from "@/lib/generated/types";

const columns: readonly ReadOnlyTableColumn[] = [
    { key: "class", label: "Class" },
    { key: "confidence", label: "Confidence" },
    { key: "box", label: "Original-image box" },
];

function detectionLabel(detection: RuntimeDetection): string {
    return detection.label ?? detection.class_name ?? `Class ${detection.class_id}`;
}

function formatConfidence(confidence: number): string {
    return Number.isFinite(confidence) ? `${Math.round(confidence * 100)}%` : "—";
}

export function DefectTable({ detections }: { detections: readonly RuntimeDetection[] }) {
    if (!detections.length) {
        return (
            <EmptyState
                icon={<ScanSearch aria-hidden="true" />}
                title="No defects detected"
                description="The model returned no detections for this inspection."
            />
        );
    }
    return (
        <ReadOnlyTable
            ariaLabel="Detected defects"
            columns={columns}
            rows={detections}
            renderCell={(detection, column) => {
                if (column.key === "class") return detectionLabel(detection);
                if (column.key === "confidence") return formatConfidence(detection.confidence);
                return (
                    <span className="font-mono text-xs/4">
                        {detection.bbox.map((value) => Number(value.toFixed(1))).join(", ")}
                    </span>
                );
            }}
        />
    );
}
