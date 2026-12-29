import { ErrorState, LoadingState } from "@/components/Feedback";
import { Stack } from "@/components/PageLayout";
import { RunStatusPanel } from "@/components/RunStatus";
import { SectionCard } from "@/components/Section";
import type { CrystalInspectionResult, CrystalInspectionStatus } from "@/api/crystal";
import { InspectionResult } from "./InspectionResult";
import { isInspectionActive, type useCrystalInspectionWorkspace } from "../hooks/useCrystalInspections";
import { crystalErrorPresentation } from "../utils";

type Workspace = ReturnType<typeof useCrystalInspectionWorkspace>;

function InspectionQueryFeedback({ workspace, status }: { workspace: Workspace; status?: CrystalInspectionStatus }) {
    if (workspace.statusQuery.isLoading && !status) return <LoadingState label="Loading inspection" />;
    if (workspace.statusQuery.isError && !status) {
        return (
            <ErrorState
                title="Inspection unavailable"
                description={
                    crystalErrorPresentation(
                        workspace.statusQuery.error,
                        "Inspection unavailable",
                        "Could not load this inspection.",
                    ).description
                }
                onRetry={() => void workspace.statusQuery.refetch()}
            />
        );
    }
    return null;
}

function InspectionResultState({
    workspace,
    status,
    imageUrl,
}: {
    workspace: Workspace;
    status: CrystalInspectionStatus;
    imageUrl?: string;
}) {
    if (isInspectionActive(status.status)) {
        return <LoadingState label={`Inspection ${status.status.toLowerCase()} — results will appear automatically`} />;
    }
    if (workspace.resultQuery.isError && status.decision !== "ERROR") {
        return (
            <ErrorState
                title="Inspection result unavailable"
                description="The result could not be loaded. Try again."
                onRetry={() => void workspace.resultQuery.refetch()}
            />
        );
    }
    const result: CrystalInspectionResult | undefined = workspace.resultQuery.data;
    return (
        <>
            <InspectionResult
                status={status}
                result={result}
                imageUrl={imageUrl}
                isResultLoading={workspace.resultQuery.isLoading}
            />
            {workspace.evidenceQuery.isError && !imageUrl ? (
                <ErrorState
                    title="Image preview unavailable"
                    description="The stored evidence image could not be loaded."
                    onRetry={() => void workspace.evidenceQuery.refetch()}
                />
            ) : null}
        </>
    );
}

type InspectionDetailViewProps = {
    workspace: Workspace;
    status?: CrystalInspectionStatus;
    imageUrl?: string;
};

export function InspectionDetailView({ workspace, status, imageUrl }: InspectionDetailViewProps) {
    return (
        <SectionCard
            descriptionAsTooltip
            title="Inspection progress"
            description="Execution state and inspection decision are tracked separately."
        >
            <Stack gap="md">
                <InspectionQueryFeedback workspace={workspace} status={status} />
                {status ? (
                    <>
                        <RunStatusPanel
                            status={status.status}
                            runId={status.id}
                            latencyMs={status.end_to_end_latency_ms ?? status.inference_latency_ms}
                            errorMessage={status.error_message}
                            createdAt={status.created_at}
                            startedAt={status.started_at}
                            completedAt={status.completed_at}
                        />
                        <InspectionResultState workspace={workspace} status={status} imageUrl={imageUrl} />
                    </>
                ) : null}
            </Stack>
        </SectionCard>
    );
}
