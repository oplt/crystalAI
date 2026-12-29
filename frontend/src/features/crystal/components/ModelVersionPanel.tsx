import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { PackageOpen } from "lucide-react";
import { crystalApi, type CrystalModelDetail, type CrystalModelVersion } from "@/api/crystal";
import { EmptyState, ErrorState } from "@/components/Feedback";
import { ActionBar, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FileUploader } from "@/components/ui/FileUploader";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { crystalErrorPresentation } from "../utils";

export type VersionAction = "validate" | "approve" | "archive";

const STATUS: Record<string, { label: string; hint: string }> = {
    uploaded: { label: "Uploaded", hint: "Next step: validate the file." },
    rejected: { label: "Failed validation", hint: "Upload a fixed file as a new version, or validate again." },
    ready: { label: "Ready for approval", hint: "Passed validation. Next step: approve it." },
    approved: { label: "Approved", hint: "Cleared for use." },
    archived: { label: "Archived", hint: "No further actions." },
};

function runAction(action: VersionAction, versionId: string) {
    if (action === "validate") return crystalApi.validateModelVersion(versionId);
    if (action === "approve") return crystalApi.approveModelVersion(versionId);
    return crystalApi.archiveModelVersion(versionId);
}

function newestFirst(versions: readonly CrystalModelVersion[]) {
    return [...versions].sort((a, b) => b.version.localeCompare(a.version, undefined, { numeric: true }));
}

function suggestVersion(latest?: string) {
    return latest ? latest.replace(/\d+$/, (patch) => String(Number(patch) + 1)) : "1.0.0";
}

function parseMetadata(text: string) {
    try {
        const value: unknown = JSON.parse(text);
        return !!value && typeof value === "object" && !Array.isArray(value);
    } catch {
        return false;
    }
}

function describe(error: unknown) {
    return crystalErrorPresentation(error, "Request failed", "The request failed. Try again.").description;
}

type ModelVersionPanelProps = { model: CrystalModelDetail; onChanged: () => Promise<void> };

export function ModelVersionPanel({ model, onChanged }: ModelVersionPanelProps) {
    const [uploadOpen, setUploadOpen] = useState(false);
    const [file, setFile] = useState<File | null>(null);
    const [tag, setTag] = useState<string | null>(null);
    const [metadata, setMetadata] = useState("{}");
    const [confirmId, setConfirmId] = useState<string | null>(null);
    const versions = newestFirst(model.versions);
    const versionTag = tag ?? suggestVersion(versions[0]?.version);
    const metadataValid = parseMetadata(metadata);
    const showUpload = uploadOpen || !versions.length;

    const upload = useMutation({
        mutationFn: (artifact: File) => {
            const formData = new FormData();
            formData.append("version", versionTag.trim());
            formData.append("format", "onnx");
            formData.append("metadata", metadata);
            formData.append("file", artifact);
            return crystalApi.uploadModelVersion(model.id, formData);
        },
        onSuccess: async () => {
            await onChanged();
            setFile(null);
            setTag(null);
            setUploadOpen(false);
        },
    });
    const lifecycle = useMutation({
        mutationFn: (input: { action: VersionAction; versionId: string }) => runAction(input.action, input.versionId),
        onSuccess: async () => {
            setConfirmId(null);
            await onChanged();
        },
    });

    function submit(event: FormEvent) {
        event.preventDefault();
        if (file && versionTag.trim() && metadataValid) upload.mutate(file);
    }

    function actionButton(version: CrystalModelVersion, action: VersionAction, label: string) {
        const busy = lifecycle.isPending && lifecycle.variables?.versionId === version.id;
        return (
            <Button
                type="button"
                size="sm"
                disabled={lifecycle.isPending}
                onClick={() => lifecycle.mutate({ action, versionId: version.id })}
            >
                {busy ? "Working…" : label}
            </Button>
        );
    }

    return (
        <SectionCard title={model.name}>
            <Stack gap="md">
                {!showUpload ? (
                    <ActionBar align="end">
                        <Button type="button" variant="outline" onClick={() => setUploadOpen(true)}>
                            Upload new version
                        </Button>
                    </ActionBar>
                ) : (
                    <form onSubmit={submit}>
                        <FieldGroup>
                            <Field>
                                <FieldLabel htmlFor="crystal-onnx-file">ONNX file</FieldLabel>
                                <FileUploader
                                    files={file ? [file] : []}
                                    onFilesChange={(files) => setFile(files[0] ?? null)}
                                    accept=".onnx"
                                    disabled={upload.isPending}
                                    inputId="crystal-onnx-file"
                                    inputAriaLabel="ONNX file"
                                />
                            </Field>
                            <Field>
                                <FieldLabel htmlFor="crystal-version-tag">Version number</FieldLabel>
                                <Input
                                    id="crystal-version-tag"
                                    value={versionTag}
                                    onChange={(event) => setTag(event.target.value)}
                                    required
                                />
                            </Field>
                            <details>
                                <summary className="cursor-pointer text-sm font-medium">
                                    Advanced: runtime metadata
                                </summary>
                                <Textarea
                                    aria-label="Runtime metadata (JSON)"
                                    aria-invalid={!metadataValid}
                                    className="mt-2 font-mono"
                                    value={metadata}
                                    onChange={(event) => setMetadata(event.target.value)}
                                />
                            </details>
                            {!metadataValid ? (
                                <p role="alert" className="text-sm text-destructive-deep">
                                    Runtime metadata must be a JSON object, for example {"{}"}.
                                </p>
                            ) : null}
                            {upload.error ? (
                                <ErrorState title="Upload failed" description={describe(upload.error)} />
                            ) : null}
                            <ActionBar align="end">
                                {versions.length ? (
                                    <Button type="button" variant="ghost" onClick={() => setUploadOpen(false)}>
                                        Cancel
                                    </Button>
                                ) : null}
                                <Button
                                    type="submit"
                                    disabled={upload.isPending || !file || !versionTag.trim() || !metadataValid}
                                >
                                    {upload.isPending ? "Uploading…" : "Upload version"}
                                </Button>
                            </ActionBar>
                        </FieldGroup>
                    </form>
                )}
                {lifecycle.error ? <ErrorState title="Action failed" description={describe(lifecycle.error)} /> : null}
                {versions.length ? (
                    <ul className="flex flex-col divide-y divide-border" aria-label="Model versions">
                        {versions.map((version) => {
                            const status = STATUS[version.status] ?? { label: version.status, hint: "" };
                            return (
                                <li key={version.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                                    <div className="min-w-0 flex-1">
                                        <div className="flex flex-wrap items-center gap-2">
                                            <span className="font-medium">Version {version.version}</span>
                                            <Badge
                                                variant={
                                                    version.status === "approved"
                                                        ? "success"
                                                        : version.status === "rejected"
                                                          ? "destructive"
                                                          : "secondary"
                                                }
                                            >
                                                {status.label}
                                            </Badge>
                                        </div>
                                        <p className="text-sm text-muted-foreground">{status.hint}</p>
                                        {version.validation_error ? (
                                            <p className="text-sm break-words text-destructive-deep">
                                                {version.validation_error}
                                            </p>
                                        ) : null}
                                    </div>
                                    <div className="flex flex-wrap items-center gap-2">
                                        {version.status === "uploaded" || version.status === "rejected"
                                            ? actionButton(version, "validate", "Validate")
                                            : null}
                                        {version.status === "ready"
                                            ? actionButton(version, "approve", "Approve")
                                            : null}
                                        {version.status !== "ready" &&
                                        version.status !== "approved" ? null : confirmId === version.id ? (
                                            <>
                                                <span className="text-sm">Archive this version?</span>
                                                {actionButton(version, "archive", "Yes, archive")}
                                                <Button
                                                    type="button"
                                                    size="sm"
                                                    variant="ghost"
                                                    onClick={() => setConfirmId(null)}
                                                >
                                                    Keep
                                                </Button>
                                            </>
                                        ) : (
                                            <Button
                                                type="button"
                                                size="sm"
                                                variant="ghost"
                                                onClick={() => setConfirmId(version.id)}
                                            >
                                                Archive
                                            </Button>
                                        )}
                                    </div>
                                </li>
                            );
                        })}
                    </ul>
                ) : (
                    <EmptyState
                        icon={<PackageOpen aria-hidden="true" />}
                        title="No versions yet"
                        description="Choose an ONNX file above to upload the first one."
                    />
                )}
            </Stack>
        </SectionCard>
    );
}
