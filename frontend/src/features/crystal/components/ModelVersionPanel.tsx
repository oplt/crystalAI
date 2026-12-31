import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { PackageOpen } from "lucide-react";
import { crystalApi, type CrystalModelDetail, type CrystalModelVersion } from "@/api/crystal";
import { EmptyState, ErrorState } from "@/components/Feedback";
import { ActionBar, Stack } from "@/components/PageLayout";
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
    return crystalApi.deleteModelVersion(versionId);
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

function uploadFormat(filename: string) {
    return filename.toLowerCase().endsWith(".pt") ? "pt" : "onnx";
}

function supportsYoloCheckpoint(task: string) {
    return task === "object_detection" || task === "classification";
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

type ModelVersionUploadFormProps = {
    model: CrystalModelDetail;
    versions: readonly CrystalModelVersion[];
    onChanged: () => Promise<void>;
    onUploaded: () => void;
    onCancel?: () => void;
};

function ModelVersionUploadForm({ model, versions, onChanged, onUploaded, onCancel }: ModelVersionUploadFormProps) {
    const [file, setFile] = useState<File | null>(null);
    const [tag, setTag] = useState<string | null>(null);
    const [metadata, setMetadata] = useState("{}");
    const versionTag = versionTagFor(tag, versions);
    const metadataValid = parseMetadata(metadata);
    const checkpointSupported = supportsYoloCheckpoint(model.task_type);
    const accept = checkpointSupported ? ".onnx,.pt" : ".onnx";
    const fileLabel = checkpointSupported ? "ONNX or YOLO checkpoint (.pt)" : "ONNX model (.onnx)";

    const upload = useMutation({
        mutationFn: (artifact: File) => {
            const formData = new FormData();
            formData.append("version", versionTag.trim());
            formData.append("format", uploadFormat(artifact.name));
            formData.append("metadata", metadata);
            formData.append("file", artifact);
            return crystalApi.uploadModelVersion(model.id, formData);
        },
        onSuccess: async () => {
            await onChanged();
            onUploaded();
        },
    });

    function submit(event: FormEvent) {
        event.preventDefault();
        if (file && versionTag.trim() && metadataValid) upload.mutate(file);
    }

    return (
        <form onSubmit={submit}>
            <FieldGroup>
                <div className="flex flex-wrap items-start gap-3">
                    <Field className="min-w-56 flex-1">
                        <FieldLabel htmlFor="crystal-model-file">{fileLabel}</FieldLabel>
                        <FileUploader
                            files={file ? [file] : []}
                            onFilesChange={(files) => setFile(files[0] ?? null)}
                            accept={accept}
                            maxSizeBytes={512 * 1024 * 1024}
                            disabled={upload.isPending}
                            inputId="crystal-model-file"
                            inputAriaLabel={fileLabel}
                        />
                        {checkpointSupported ? (
                            <p className="text-xs text-muted-foreground">
                                Only upload trusted Ultralytics YOLO checkpoints. PyTorch checkpoint files can contain
                                executable code.
                            </p>
                        ) : (
                            <p className="text-xs text-muted-foreground">
                                This task requires an ONNX artifact. Binary segmentation, anomaly detection and
                                classification use the task-specific ONNX tensor signature.
                            </p>
                        )}
                    </Field>
                    <Field className="w-40 shrink-0">
                        <FieldLabel htmlFor="crystal-version-tag">Version number</FieldLabel>
                        <Input
                            id="crystal-version-tag"
                            value={versionTag}
                            onChange={(event) => setTag(event.target.value)}
                            required
                        />
                    </Field>
                    <details className="min-w-56 flex-1">
                        <summary className="cursor-pointer text-sm font-medium">Advanced: runtime metadata</summary>
                        <p className="text-sm text-muted-foreground">
                            The task follows this model ({model.task_type.replaceAll("_", " ")}). Static tensor names
                            and shapes are discovered for anomaly, classification and binary segmentation. Preprocessing
                            defaults to stretched RGB divided by 255. Supply a signature to override normalization,
                            class names or mask threshold for your export. Classification output defaults to logits; set
                            signature.output_kind to probabilities if needed.
                        </p>
                        <Textarea
                            aria-label="Runtime metadata (JSON)"
                            aria-invalid={!metadataValid}
                            className="mt-2 font-mono"
                            value={metadata}
                            onChange={(event) => setMetadata(event.target.value)}
                        />
                    </details>
                    <ActionBar align="end" className="shrink-0 self-end">
                        {onCancel ? (
                            <Button type="button" variant="ghost" onClick={onCancel}>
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
                </div>
                {!metadataValid ? (
                    <p role="alert" className="text-sm text-destructive-deep">
                        Runtime metadata must be a JSON object, for example {"{}"}.
                    </p>
                ) : null}
                {upload.error ? <ErrorState title="Upload failed" description={describe(upload.error)} /> : null}
            </FieldGroup>
        </form>
    );
}

type ModelVersionPanelProps = {
    model: CrystalModelDetail;
    onChanged: () => Promise<void>;
    uploadOpen: boolean;
    onUploadOpenChange: (open: boolean) => void;
};

export function ModelVersionPanel({ model, onChanged, uploadOpen, onUploadOpenChange }: ModelVersionPanelProps) {
    const versions = newestFirst(model.versions);
    const showUpload = uploadOpen || !versions.length;

    const lifecycle = useMutation({
        mutationFn: async (input: { action: VersionAction; versionId: string }) => {
            await runAction(input.action, input.versionId);
        },
        onSuccess: async () => {
            await onChanged();
        },
    });

    return (
        <div className="rounded-md border border-border bg-muted/30 p-3">
            <Stack gap="md">
                {showUpload ? (
                    <ModelVersionUploadForm
                        model={model}
                        versions={versions}
                        onChanged={onChanged}
                        onUploaded={() => onUploadOpenChange(false)}
                        onCancel={versions.length ? () => onUploadOpenChange(false) : undefined}
                    />
                ) : null}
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
        </div>
    );
}
