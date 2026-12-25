import { useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ScanEye } from "lucide-react";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { ROUTES } from "@/lib/routePaths";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { InspectionDetailView } from "../components/InspectionDetailView";
import { InspectionForm } from "../components/InspectionForm";
import { validateInspectionImage } from "../components/imageValidation";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { useCrystalInspectionWorkspace } from "../hooks/useCrystalInspections";
import { useCrystalProjects } from "../hooks/useCrystalProjects";
import { useObjectUrl } from "../hooks/useObjectUrl";
import type { CrystalInspectionRuleDraft } from "../types";
import { rulesFromDrafts } from "../types/validation";
import { crystalErrorPresentation } from "../utils";

let fallbackKey = 0;
function newIdempotencyKey(): string {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") return crypto.randomUUID();
    fallbackKey += 1;
    return `inspection-${Date.now()}-${fallbackKey}`;
}

function validateSubmission({
    projectId,
    file,
    versionId,
    drafts,
}: {
    projectId: string;
    file: File | null;
    versionId: string;
    drafts: readonly CrystalInspectionRuleDraft[];
}) {
    if (!projectId) return { ok: false as const, error: "Select a project before starting an inspection." };
    if (!file) return { ok: false as const, error: "Choose an inspection image." };
    const imageError = validateInspectionImage(file);
    if (imageError) return { ok: false as const, error: imageError };
    if (!versionId) return { ok: false as const, error: "Select an approved model version." };
    const parsedRules = rulesFromDrafts(drafts);
    if (!parsedRules.rules) return { ok: false as const, error: parsedRules.error ?? "Check the inspection rules." };
    return { ok: true as const, file, modelVersionId: versionId, rules: parsedRules.rules };
}

type Workspace = ReturnType<typeof useCrystalInspectionWorkspace>;

function currentInspectionStatus(workspace: Workspace) {
    return (
        workspace.statusQuery.data ??
        (workspace.createdInspection?.id === workspace.activeInspectionId ? workspace.createdInspection : undefined)
    );
}

function resolveImageUrl(evidenceUrl: string | undefined, localUrl: string | undefined) {
    return evidenceUrl ?? localUrl;
}

function canSubmitInspection(
    projectId: string,
    file: File | null,
    versionId: string,
    isPending: boolean,
    isDetail: boolean,
) {
    return Boolean(projectId && file && versionId) && !isPending && !isDetail;
}

function submissionErrorMessage(formError: string | null, mutationError: unknown) {
    if (formError) return formError;
    if (!mutationError) return null;
    return crystalErrorPresentation(
        mutationError,
        "Inspection could not be started",
        "The inspection could not be submitted.",
    ).description;
}

export default function CrystalInspectionPage() {
    const { inspectionId: routeInspectionId } = useParams<{ inspectionId: string }>();
    const { overviewQuery, projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const models = useCrystalModels(projectId);
    const workspace = useCrystalInspectionWorkspace(projectId, routeInspectionId);
    const [file, setFile] = useState<File | null>(null);
    const [versionId, setVersionId] = useState("");
    const [drafts, setDrafts] = useState<CrystalInspectionRuleDraft[]>([]);
    const [formError, setFormError] = useState<string | null>(null);
    const idempotencyKey = useRef(newIdempotencyKey());
    const localImageUrl = useObjectUrl(file);
    const evidenceUrl = useObjectUrl(workspace.evidenceQuery.data);
    const imageUrl = resolveImageUrl(evidenceUrl, localImageUrl);
    const status = currentInspectionStatus(workspace);
    const isDetail = Boolean(workspace.activeInspectionId);
    const isPending = workspace.createMutation.isPending;
    const canSubmit = canSubmitInspection(projectId, file, versionId, isPending, isDetail);
    const overviewError = crystalErrorPresentation(
        overviewQuery.error,
        "Crystal workspace unavailable",
        "Could not load accessible projects.",
    );

    function changeProject(nextProjectId: string) {
        setSelectedProjectId(nextProjectId);
        setFile(null);
        setVersionId("");
        setDrafts([]);
        setFormError(null);
    }

    function submitInspection(event: FormEvent) {
        event.preventDefault();
        setFormError(null);
        const validation = validateSubmission({ projectId, file, versionId, drafts });
        if (!validation.ok) {
            setFormError(validation.error);
            return;
        }
        workspace.createMutation.mutate(
            {
                file: validation.file,
                modelVersionId: validation.modelVersionId,
                rules: validation.rules,
                idempotencyKey: idempotencyKey.current,
            },
            {
                onSuccess: () => {
                    idempotencyKey.current = newIdempotencyKey();
                },
            },
        );
    }

    const submissionError = submissionErrorMessage(formError, workspace.createMutation.error);

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title={routeInspectionId ? "Inspection details" : "New inspection"}
                    description="Run a project-scoped computer-vision inspection and review its persisted evidence."
                    icon={<ScanEye aria-hidden="true" />}
                />
                <QueryBoundary
                    isLoading={overviewQuery.isLoading}
                    isError={overviewQuery.isError}
                    error={overviewQuery.error}
                    errorTitle={overviewError.title}
                    errorDescription={overviewError.description}
                    onRetry={() => void overviewQuery.refetch()}
                    loadingFallback={<LoadingState label="Loading Crystal workspace" className="min-h-40" />}
                >
                    {!projects.length ? (
                        <EmptyState
                            icon={<ScanEye aria-hidden="true" />}
                            title="No accessible projects"
                            description="Create or join a project before starting a Crystal inspection."
                            action={
                                <Button render={<Link to={ROUTES.projects} />} nativeButton={false} type="button">
                                    Open projects
                                </Button>
                            }
                        />
                    ) : isDetail ? (
                        <InspectionDetailView workspace={workspace} status={status} imageUrl={imageUrl} />
                    ) : (
                        <InspectionForm
                            projects={projects}
                            projectId={projectId}
                            selectedProjectId={selectedProjectId}
                            onProjectChange={changeProject}
                            file={file}
                            onFileChange={setFile}
                            versionId={versionId}
                            onVersionChange={setVersionId}
                            drafts={drafts}
                            onDraftsChange={setDrafts}
                            models={models}
                            isPending={isPending}
                            canSubmit={canSubmit}
                            error={submissionError}
                            onSubmit={submitInspection}
                        />
                    )}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
