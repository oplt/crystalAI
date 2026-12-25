import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import { Loader2 } from "lucide-react";
import type { CrystalProject } from "@/api/crystal";
import { ErrorState } from "@/components/Feedback";
import { ActionBar, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { ROUTES } from "@/lib/routePaths";
import { ImageUploader } from "./ImageUploader";
import { InspectionRulesField } from "./InspectionRulesField";
import { ModelSelector } from "./ModelSelector";
import { ProjectScope } from "./ProjectScope";
import type { useCrystalModels } from "../hooks/useCrystalModels";
import type { CrystalInspectionRuleDraft } from "../types";

type InspectionFormProps = {
    projects: readonly CrystalProject[];
    projectId: string;
    selectedProjectId: string;
    onProjectChange: (projectId: string) => void;
    file: File | null;
    onFileChange: (file: File | null) => void;
    versionId: string;
    onVersionChange: (versionId: string) => void;
    drafts: readonly CrystalInspectionRuleDraft[];
    onDraftsChange: (drafts: CrystalInspectionRuleDraft[]) => void;
    models: ReturnType<typeof useCrystalModels>;
    isPending: boolean;
    canSubmit: boolean;
    error: string | null;
    onSubmit: (event: FormEvent) => void;
};

export function InspectionForm(props: InspectionFormProps) {
    const {
        projects,
        projectId,
        selectedProjectId,
        onProjectChange,
        file,
        onFileChange,
        versionId,
        onVersionChange,
        drafts,
        onDraftsChange,
        models,
        isPending,
        canSubmit,
        error,
        onSubmit,
    } = props;
    return (
        <SectionCard
            title="Start an inspection"
            description="Choose evidence, an approved model, and optional sequential rules."
        >
            <form onSubmit={onSubmit}>
                <Stack gap="md">
                    <ProjectScope projects={projects} projectId={selectedProjectId} onProjectChange={onProjectChange} />
                    <ImageUploader file={file} onFileChange={onFileChange} disabled={isPending} />
                    <ModelSelector
                        versions={models.approvedVersions}
                        value={versionId}
                        onChange={onVersionChange}
                        disabled={isPending}
                        isLoading={models.isLoading}
                        error={models.error}
                        action={
                            <Button
                                type="button"
                                variant="outline"
                                size="sm"
                                render={<Link to={ROUTES.crystalModels} />}
                                nativeButton={false}
                            >
                                Manage models
                            </Button>
                        }
                    />
                    <InspectionRulesField drafts={drafts} onChange={onDraftsChange} disabled={isPending} />
                    {error ? <ErrorState title="Check the inspection" description={error} /> : null}
                    <ActionBar align="end">
                        <Button type="submit" disabled={!canSubmit || !projectId}>
                            {isPending ? <Loader2 data-icon="inline-start" className="animate-spin" /> : null}
                            {isPending ? "Starting inspection…" : "Start inspection"}
                        </Button>
                    </ActionBar>
                </Stack>
            </form>
        </SectionCard>
    );
}
