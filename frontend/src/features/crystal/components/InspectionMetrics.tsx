import { CircleCheck, CircleX, ScanSearch, Timer } from "lucide-react";
import { MetricGrid, StatCard } from "@/components/Metrics";
import type { InspectionStatusResponse } from "@/lib/generated/types";
import { formatLatency, summarizeInspections } from "./inspectionMetrics";

export function InspectionMetrics({ inspections }: { inspections: readonly InspectionStatusResponse[] }) {
    const summary = summarizeInspections(inspections);
    const attention = summary.failed + summary.review + summary.errors;
    return (
        <MetricGrid columns={4}>
            <StatCard
                label="Inspections"
                value={summary.total}
                description={`${summary.active} queued or running`}
                icon={<ScanSearch aria-hidden="true" className="size-5" />}
                color="primary"
            />
            <StatCard
                label="Passed"
                value={summary.passed}
                description="Real inspection decisions"
                icon={<CircleCheck aria-hidden="true" className="size-5" />}
                color="success"
            />
            <StatCard
                label="Needs attention"
                value={attention}
                description={`${summary.failed} failed · ${summary.review} review · ${summary.errors} errors`}
                icon={<CircleX aria-hidden="true" className="size-5" />}
                color="warning"
            />
            <StatCard
                label="Average inference"
                value={formatLatency(summary.averageInferenceMs)}
                description="Measured across completed results"
                icon={<Timer aria-hidden="true" className="size-5" />}
                color="info"
            />
        </MetricGrid>
    );
}
