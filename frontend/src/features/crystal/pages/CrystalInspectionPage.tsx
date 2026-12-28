import { useRef, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { ScanEye } from "lucide-react";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { ROUTES } from "@/lib/routePaths";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { InspectionDetailView } from "../components/InspectionDetailView";
import { InspectionForm } from "../components/InspectionForm";
import { validateInspectionImage } from "../components/imageValidation";
import { useCrystalModels } from "../hooks/useCrystalModels";
import { useCrystalInspectionWorkspace } from "../hooks/useCrystalInspections";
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
    file,
    versionId,
    drafts,
}: {
    file: File | null;
    versionId: string;
    drafts: readonly CrystalInspectionRuleDraft[];
}) {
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

function canSubmitInspection(file: File | null, versionId: string, isPending: boolean, isDetail: boolean) {
    return Boolean(file && versionId) && !isPending && !isDetail;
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
    const navigate = useNavigate();
    const { inspectionId: routeInspectionId } = useParams<{ inspectionId: string }>();
    const models = useCrystalModels();
    const workspace = useCrystalInspectionWorkspace(undefined, routeInspectionId);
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
    const canSubmit = canSubmitInspection(file, versionId, isPending, isDetail);

    function changeFile(next: File | null) {
        if (next !== file) idempotencyKey.current = newIdempotencyKey();
        setFile(next);
    }

    function changeVersion(next: string) {
        if (next !== versionId) idempotencyKey.current = newIdempotencyKey();
        setVersionId(next);
    }

    function changeRules(next: CrystalInspectionRuleDraft[]) {
        if (next !== drafts) idempotencyKey.current = newIdempotencyKey();
        setDrafts(next);
    }

    function submitInspection(event: FormEvent) {
        event.preventDefault();
        setFormError(null);
        const validation = validateSubmission({ file, versionId, drafts });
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
                onSuccess: (inspection) => {
                    idempotencyKey.current = newIdempotencyKey();
                    navigate(ROUTES.crystalInspection.replace(":inspectionId", encodeURIComponent(inspection.id)));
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
                    description="Run an independent computer-vision inspection and review its persisted evidence."
                    icon={<ScanEye aria-hidden="true" />}
                />
                {isDetail ? (
                    <InspectionDetailView workspace={workspace} status={status} imageUrl={imageUrl} />
                ) : (
                    <InspectionForm
                        file={file}
                        onFileChange={changeFile}
                        versionId={versionId}
                        onVersionChange={changeVersion}
                        drafts={drafts}
                        onDraftsChange={changeRules}
                        models={models}
                        isPending={isPending}
                        canSubmit={canSubmit}
                        error={submissionError}
                        onSubmit={submitInspection}
                    />
                )}
            </Stack>
        </PageShell>
    );
}
