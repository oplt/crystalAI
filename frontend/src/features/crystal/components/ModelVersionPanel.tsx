import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { PackageOpen } from "lucide-react";
import { crystalApi, type CrystalModelDetail, type CrystalModelVersion } from "@/api/crystal";
import { EmptyState, ErrorState } from "@/components/Feedback";
import { ActionBar, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { FileUploader } from "@/components/ui/FileUploader";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { crystalErrorPresentation } from "../utils";

import { ModelVersionItem, type VersionAction } from "./ModelVersionItem";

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

function versionTagFor(tag: string | null, versions: readonly CrystalModelVersion[]) {
    return tag ?? suggestVersion(versions[0]?.version);
}

function uploadDisabled(pending: boolean, file: File | null, tag: string, metadataValid: boolean) {
    return pending || !file || !tag.trim() || !metadataValid;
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
    const versions = newestFirst(model.versions);
    const versionTag = versionTagFor(tag, versions);
    const metadataValid = parseMetadata(metadata);
    const showUpload = uploadOpen || !versions.length;

    const upload = useMutation({
        mutationFn: (artifact: File) => {
            const formData = new FormData();
            formData.append("version", versionTag.trim());
            formData.append("format", artifact.name.toLowerCase().endsWith(".pt") ? "pt" : "onnx");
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
            await onChanged();
        },
    });

    function submit(event: FormEvent) {
        event.preventDefault();
        if (file && versionTag.trim() && metadataValid) upload.mutate(file);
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
                                <FieldLabel htmlFor="crystal-model-file">ONNX or YOLO checkpoint (.pt)</FieldLabel>
                                <FileUploader
                                    files={file ? [file] : []}
                                    onFilesChange={(files) => setFile(files[0] ?? null)}
                                    accept=".onnx,.pt"
                                    maxSizeBytes={512 * 1024 * 1024}
                                    disabled={upload.isPending}
                                    inputId="crystal-model-file"
                                    inputAriaLabel="ONNX or YOLO checkpoint file"
                                />
                                <p className="text-xs text-muted-foreground">
                                    Only upload trusted Ultralytics YOLO checkpoints. PyTorch checkpoint files can
                                    contain executable code.
                                </p>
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
                                <p className="text-sm text-muted-foreground">
                                    The task follows this model ({model.task_type.replaceAll("_", " ")}). Static tensor
                                    names and shapes are discovered for anomaly, classification and binary segmentation.
                                    Preprocessing defaults to stretched RGB divided by 255. Supply a signature to
                                    override normalization, class names or mask threshold for your export.
                                    Classification output defaults to logits; set signature.output_kind to probabilities
                                    if needed.
                                </p>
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
                                    disabled={uploadDisabled(upload.isPending, file, versionTag, metadataValid)}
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
                        {versions.map((version) => (
                            <ModelVersionItem
                                key={version.id}
                                version={version}
                                pending={lifecycle.isPending}
                                busy={lifecycle.isPending && lifecycle.variables?.versionId === version.id}
                                onAction={(action) => lifecycle.mutate({ action, versionId: version.id })}
                            />
                        ))}
                    </ul>
                ) : (
                    <EmptyState
                        icon={<PackageOpen aria-hidden="true" />}
                        title="No versions yet"
                        description="Choose an ONNX file or Ultralytics YOLO .pt checkpoint above to upload the first version."
                    />
                )}
            </Stack>
        </SectionCard>
    );
}
