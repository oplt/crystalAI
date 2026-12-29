import type { FormEvent } from "react";
import { PackageOpen } from "lucide-react";
import { EmptyState, ErrorState } from "@/components/Feedback";
import { ActionBar, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FileUploader } from "@/components/ui/FileUploader";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { FormGrid } from "@/components/ui/FormGrid";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { CrystalModelDetail, CrystalModelVersion } from "@/api/crystal";

export type VersionAction = "validate" | "approve" | "archive";

type ModelVersionPanelProps = {
    model: CrystalModelDetail;
    file: File | null;
    onFileChange: (file: File | null) => void;
    versionTag: string;
    onVersionTagChange: (value: string) => void;
    metadata: string;
    onMetadataChange: (value: string) => void;
    onUpload: (event: FormEvent) => void;
    onAction: (action: VersionAction, versionId: string) => void;
    pending: boolean;
    error: string | null;
};

function versionBadgeVariant(status: string): "success" | "destructive" | "secondary" {
    if (status === "approved") return "success";
    if (status === "rejected") return "destructive";
    return "secondary";
}

function VersionActions({
    version,
    pending,
    onAction,
}: {
    version: CrystalModelVersion;
    pending: boolean;
    onAction: (action: VersionAction, versionId: string) => void;
}) {
    return (
        <div className="flex flex-wrap gap-2">
            {version.status === "uploaded" || version.status === "rejected" ? (
                <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={pending}
                    onClick={() => onAction("validate", version.id)}
                >
                    Validate {version.version}
                </Button>
            ) : null}
            {version.status === "ready" ? (
                <Button type="button" size="sm" disabled={pending} onClick={() => onAction("approve", version.id)}>
                    Approve {version.version}
                </Button>
            ) : null}
            {version.status === "ready" || version.status === "approved" ? (
                <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={pending}
                    onClick={() => onAction("archive", version.id)}
                >
                    Archive {version.version}
                </Button>
            ) : null}
        </div>
    );
}

export function ModelVersionPanel(props: ModelVersionPanelProps) {
    const {
        model,
        file,
        onFileChange,
        versionTag,
        onVersionTagChange,
        metadata,
        onMetadataChange,
        onUpload,
        onAction,
        pending,
        error,
    } = props;
    return (
        <SectionCard
            descriptionAsTooltip
            title={`${model.name} versions`}
            description="Upload immutable ONNX artifacts and manage their lifecycle."
        >
            <Stack gap="md">
                <form onSubmit={onUpload}>
                    <FieldGroup>
                        <FormGrid columns="2">
                            <Field>
                                <FieldLabel htmlFor="crystal-version-tag">Version</FieldLabel>
                                <Input
                                    id="crystal-version-tag"
                                    value={versionTag}
                                    onChange={(event) => onVersionTagChange(event.target.value)}
                                    required
                                />
                            </Field>
                            <Field>
                                <FieldLabel htmlFor="crystal-onnx-file">ONNX artifact</FieldLabel>
                                <FileUploader
                                    files={file ? [file] : []}
                                    onFilesChange={(files) => onFileChange(files[0] ?? null)}
                                    accept=".onnx"
                                    disabled={pending}
                                    inputId="crystal-onnx-file"
                                    inputAriaLabel="ONNX artifact file"
                                />
                            </Field>
                        </FormGrid>
                        <Field>
                            <FieldLabel htmlFor="crystal-model-metadata">Runtime metadata (JSON)</FieldLabel>
                            <Textarea
                                id="crystal-model-metadata"
                                value={metadata}
                                onChange={(event) => onMetadataChange(event.target.value)}
                            />
                        </Field>
                        {error ? <ErrorState title="Model version request failed" description={error} /> : null}
                        <ActionBar align="end">
                            <Button type="submit" disabled={pending || !file || !versionTag.trim()}>
                                {pending ? "Uploading…" : "Upload version"}
                            </Button>
                        </ActionBar>
                    </FieldGroup>
                </form>
                {model.versions.length ? (
                    <ul className="flex min-w-0 flex-col gap-2" aria-label="Model versions">
                        {model.versions.map((version) => (
                            <li
                                key={version.id}
                                className="flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-md border border-border p-3"
                            >
                                <div className="flex min-w-0 flex-wrap items-center gap-2">
                                    <span className="font-medium">v{version.version}</span>
                                    <Badge variant={versionBadgeVariant(version.status)}>{version.status}</Badge>
                                    <span className="text-xs text-muted-foreground">{version.format}</span>
                                    {version.validation_error ? (
                                        <span className="text-xs text-destructive-deep">
                                            {version.validation_error}
                                        </span>
                                    ) : null}
                                </div>
                                <VersionActions version={version} pending={pending} onAction={onAction} />
                            </li>
                        ))}
                    </ul>
                ) : (
                    <EmptyState
                        icon={<PackageOpen aria-hidden="true" />}
                        title="No versions uploaded"
                        description="Upload an ONNX artifact to begin model validation."
                    />
                )}
            </Stack>
        </SectionCard>
    );
}
