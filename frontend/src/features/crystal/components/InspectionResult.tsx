import { AlertTriangle, CheckCircle2, CircleX, ScanSearch, Timer } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { EmptyState, ErrorState, LoadingState } from "@/components/Feedback";
import { MetricGrid, StatCard } from "@/components/Metrics";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { ReadOnlyTable, type ReadOnlyTableColumn } from "@/components/ui/ReadOnlyTable";
import { WorkspaceSplit } from "@/components/ui/WorkspaceSplit";
import type {
    InspectionDecision,
    InspectionResultResponse,
    InspectionStatusResponse,
    RuleResultContract,
} from "@/lib/generated/types";
import { DefectTable } from "./DefectTable";
import { DetectionOverlay } from "./DetectionOverlay";
import { StageResultsSection } from "./InspectionStageResults";
import { formatLatency } from "./inspectionMetrics";

const decisionPresentation: Record<
    InspectionDecision,
    { variant: "success" | "destructive" | "warning"; icon: LucideIcon }
> = {
    PASS: { variant: "success", icon: CheckCircle2 },
    FAIL: { variant: "destructive", icon: CircleX },
    REVIEW: { variant: "warning", icon: AlertTriangle },
    ERROR: { variant: "destructive", icon: CircleX },
};

export function InspectionDecisionBadge({ decision }: { decision?: InspectionDecision | null }) {
    if (!decision) return <Badge variant="outline">Pending</Badge>;
    const presentation = decisionPresentation[decision];
    const Icon = presentation.icon;
    return (
        <Badge variant={presentation.variant}>
            <Icon aria-hidden="true" />
            {decision}
        </Badge>
    );
}

const ruleColumns: readonly ReadOnlyTableColumn[] = [
    { key: "rule", label: "Rule" },
    { key: "outcome", label: "Outcome" },
    { key: "message", label: "Message" },
];

function RuleOutcomes({ rules }: { rules: readonly RuleResultContract[] }) {
    if (!rules.length) return <p className="text-sm text-muted-foreground">No rule outcomes were returned.</p>;
    return (
        <ReadOnlyTable
            ariaLabel="Inspection rule outcomes"
            columns={ruleColumns}
            rows={rules}
            renderCell={(rule, column) => {
                if (column.key === "rule") return rule.rule_type.replaceAll("_", " ");
                if (column.key === "outcome") {
                    return (
                        <Badge variant={rule.passed ? "success" : "warning"}>{rule.passed ? "Passed" : "Failed"}</Badge>
                    );
                }
                return rule.message || "—";
            }}
        />
    );
}

function ImagePanels({
    imageUrl,
    filename,
    detections,
}: {
    imageUrl?: string;
    filename: string;
    detections: InspectionResultResponse["detections"];
}) {
    if (!imageUrl) {
        return (
            <SectionCard title="Image evidence">
                <EmptyState
                    icon={<ScanSearch aria-hidden="true" />}
                    title="Image preview unavailable"
                    description="The stored evidence image could not be loaded for this inspection."
                />
            </SectionCard>
        );
    }
    const detectionsList = detections ?? [];
    return (
        <WorkspaceSplit
            ratio="8-4"
            main={
                <SectionCard
                    descriptionAsTooltip
                    title="Detection visualization"
                    description="Bounding boxes use original-image coordinates."
                >
                    <DetectionOverlay
                        imageUrl={imageUrl}
                        alt={`Inspection evidence: ${filename}`}
                        detections={detectionsList}
                    />
                </SectionCard>
            }
            side={
                <SectionCard title="Original image">
                    <img
                        src={imageUrl}
                        alt={`Original inspection image: ${filename}`}
                        className="block h-auto max-h-[70vh] w-full rounded-md object-contain"
                    />
                </SectionCard>
            }
        />
    );
}

function ResultHeader({
    status,
    decision,
}: {
    status: InspectionStatusResponse;
    decision?: InspectionDecision | null;
}) {
    return (
        <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
                <h2 className="text-xl/7 font-semibold tracking-[-0.4px]">Inspection result</h2>
                <p className="text-sm text-muted-foreground">Inspection {status.id}</p>
            </div>
            <InspectionDecisionBadge decision={decision} />
        </div>
    );
}

function AdvancedVisionResults({
    detections,
    hasStages,
}: {
    detections: NonNullable<InspectionResultResponse["detections"]>;
    hasStages: boolean;
}) {
    const advanced = detections.filter((detection) =>
        Boolean(
            (detection as typeof detection & { mask?: unknown }).mask ||
            (detection as typeof detection & { heatmap?: unknown }).heatmap ||
            (detection as typeof detection & { measurements?: unknown }).measurements ||
            (detection as typeof detection & { text?: unknown }).text ||
            (detection as typeof detection & { anomaly_score?: unknown }).anomaly_score !== undefined,
        ),
    );
    return (
        <>
            {!hasStages && advanced.length ? (
                <SectionCard
                    descriptionAsTooltip
                    title="Advanced vision results"
                    description="Anomaly, segmentation, measurement and OCR outputs returned by the active recipe stages."
                >
                    <ReadOnlyTable
                        ariaLabel="Advanced vision results"
                        columns={[
                            { key: "type", label: "Type" },
                            { key: "value", label: "Value" },
                        ]}
                        rows={advanced.flatMap((detection, detectionIndex) => {
                            const item = detection as typeof detection & {
                                anomaly_score?: number;
                                heatmap?: unknown[];
                                mask?: unknown[];
                                area_px?: number;
                                measurements?: Record<string, number>;
                                text?: string;
                                text_confidence?: number;
                            };
                            const rows: Array<Record<string, string>> = [];
                            if (item.anomaly_score !== undefined)
                                rows.push({ type: "Anomaly score", value: String(item.anomaly_score) });
                            if (item.heatmap) rows.push({ type: "Heatmap", value: `${item.heatmap.length} rows` });
                            if (item.mask)
                                rows.push({
                                    type: "Segmentation mask",
                                    value: `${item.mask.length} rows (${item.area_px ?? "unknown"} px)`,
                                });
                            if (item.measurements)
                                rows.push({
                                    type: "Measurements",
                                    value: Object.entries(item.measurements)
                                        .map(([name, value]) => `${name}: ${value}`)
                                        .join(", "),
                                });
                            if (item.text)
                                rows.push({
                                    type: "OCR text",
                                    value: `${item.text}${item.text_confidence !== undefined ? ` (${item.text_confidence})` : ""}`,
                                });
                            return rows.length
                                ? rows.map((row) => ({ ...row, key: `${detectionIndex}-${row.type}` }))
                                : [];
                        })}
                        renderCell={(row, column) => String((row as Record<string, string>)[column.key] ?? "—")}
                    />
                </SectionCard>
            ) : null}
        </>
    );
}

function ResultMetrics({ status, result }: { status: InspectionStatusResponse; result: InspectionResultResponse }) {
    return (
        <MetricGrid columns={3}>
            <StatCard
                label="Defects"
                value={result.detections?.length ?? 0}
                description="Detections returned by the model"
                icon={<ScanSearch aria-hidden="true" className="size-5" />}
                color="secondary"
            />
            <StatCard
                label="Inference"
                value={formatLatency(result.inference_latency_ms ?? status.inference_latency_ms)}
                description="Model inference latency"
                icon={<Timer aria-hidden="true" className="size-5" />}
                color="info"
            />
            <StatCard
                label="End to end"
                value={formatLatency(result.end_to_end_latency_ms ?? status.end_to_end_latency_ms)}
                description="Queue and runtime latency"
                icon={<CheckCircle2 aria-hidden="true" className="size-5" />}
                color="success"
            />
        </MetricGrid>
    );
}

function CompletedInspectionResult({
    status,
    result,
    imageUrl,
}: {
    status: InspectionStatusResponse;
    result: InspectionResultResponse;
    imageUrl?: string;
}) {
    const filename = status.evidence.original_filename ?? "inspection image";
    const stageResults = result.stage_results?.length ? result.stage_results : (result.lineage?.stages ?? []);
    return (
        <div className="flex min-w-0 flex-col gap-4">
            <ResultMetrics status={status} result={result} />
            <ImagePanels imageUrl={imageUrl} filename={filename} detections={result.detections} />
            <SectionCard title="Detected defects">
                <DefectTable detections={result.detections ?? []} />
            </SectionCard>
            <StageResultsSection stages={stageResults} />
            <AdvancedVisionResults detections={result.detections ?? []} hasStages={stageResults.length > 0} />
            <SectionCard
                descriptionAsTooltip
                title="Rule outcomes"
                description="Persisted sequential rule evaluations."
            >
                <RuleOutcomes rules={result.rule_results ?? []} />
            </SectionCard>
        </div>
    );
}

function ResultBody({
    status,
    result,
    imageUrl,
    isResultLoading,
}: {
    status: InspectionStatusResponse;
    result?: InspectionResultResponse;
    imageUrl?: string;
    isResultLoading: boolean;
}) {
    if (isResultLoading) return <LoadingState label="Loading inspection result" />;
    if (!result) {
        return (
            <ErrorState
                title="Inspection result unavailable"
                description="The result has not been persisted yet. Try again shortly."
            />
        );
    }
    return <CompletedInspectionResult status={status} result={result} imageUrl={imageUrl} />;
}

type InspectionResultProps = {
    status: InspectionStatusResponse;
    result?: InspectionResultResponse;
    imageUrl?: string;
    isResultLoading?: boolean;
};

export function InspectionResult({ status, result, imageUrl, isResultLoading = false }: InspectionResultProps) {
    const decision = result?.decision ?? status.decision;
    const hasExecutionError = status.status === "FAILED" || decision === "ERROR";
    return (
        <div className="flex min-w-0 flex-col gap-4">
            <ResultHeader status={status} decision={decision} />
            {hasExecutionError ? (
                <ErrorState
                    title="Inspection could not be completed"
                    description={status.error_message ?? "The inspection did not produce a valid result."}
                />
            ) : (
                <ResultBody status={status} result={result} imageUrl={imageUrl} isResultLoading={isResultLoading} />
            )}
        </div>
    );
}
