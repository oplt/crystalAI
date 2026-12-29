import { ScanEye } from "lucide-react";
import type { CrystalRuntimeEventResult } from "@/api/crystal";
import { EmptyState } from "@/components/Feedback";
import { Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { InspectionDecisionBadge } from "./InspectionResult";
import { formatLatency } from "./inspectionMetrics";

function RuntimeResultDetails({ result }: { result: CrystalRuntimeEventResult }) {
    const decision = result.rule_evaluation?.decision;
    const rules = result.rule_evaluation?.results ?? [];
    return (
        <Stack gap="md">
            <div className="flex flex-wrap items-center gap-2">
                {decision ? (
                    <InspectionDecisionBadge decision={decision} />
                ) : (
                    <Badge variant="outline">Runtime result</Badge>
                )}
                <span className="text-sm text-muted-foreground">
                    {result.model_id} / {result.model_version}
                </span>
            </div>
            <dl className="grid grid-cols-2 gap-4">
                <div>
                    <dt className="text-xs text-muted-foreground">Detections</dt>
                    <dd className="mt-1 font-medium">{result.detections?.length ?? 0}</dd>
                </div>
                <div>
                    <dt className="text-xs text-muted-foreground">Inference</dt>
                    <dd className="mt-1 font-medium">{formatLatency(result.inference_latency_ms)}</dd>
                </div>
            </dl>
            {rules.length ? (
                <ul className="flex flex-col gap-2 text-sm">
                    {rules.map((rule, index) => (
                        <li key={`${rule.rule_type}-${index}`}>
                            <span className="font-medium">{rule.rule_type.replaceAll("_", " ")}</span>
                            {rule.message ? <span className="text-muted-foreground"> — {rule.message}</span> : null}
                        </li>
                    ))}
                </ul>
            ) : null}
            {result.error_message ? (
                <p role="alert" className="text-sm text-destructive-deep">
                    {result.error_message}
                </p>
            ) : null}
        </Stack>
    );
}

type CameraRuntimeResultPanelProps = {
    result?: CrystalRuntimeEventResult | null;
    frameNumber?: number | null;
};

export function CameraRuntimeResultPanel({ result, frameNumber }: CameraRuntimeResultPanelProps) {
    return (
        <SectionCard
            descriptionAsTooltip
            title="Latest runtime result"
            description="Persisted detections and rule evaluation for the latest camera frame."
        >
            <Stack gap="md">
                <p className="text-sm font-medium">Latest frame: {frameNumber ?? "—"}</p>
                {result ? (
                    <RuntimeResultDetails result={result} />
                ) : (
                    <EmptyState
                        icon={<ScanEye aria-hidden="true" />}
                        title="No runtime result yet"
                        description="The runtime has not published a result for this camera frame."
                    />
                )}
            </Stack>
        </SectionCard>
    );
}
