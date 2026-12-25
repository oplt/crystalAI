import type { ReactNode } from "react";
import { PackageOpen } from "lucide-react";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { NativeSelect } from "@/components/ui/native-select";
import { Field, FieldDescription, FieldGroup, FieldLabel } from "@/components/ui/field";
import type { CrystalApprovedVersion } from "../types";
import { crystalErrorPresentation } from "../utils";

type ModelSelectorProps = {
    versions: readonly CrystalApprovedVersion[];
    value: string;
    onChange: (versionId: string) => void;
    disabled?: boolean;
    isLoading?: boolean;
    error?: unknown;
    action?: ReactNode;
};

export function ModelSelector({
    versions,
    value,
    onChange,
    disabled = false,
    isLoading = false,
    error,
    action,
}: ModelSelectorProps) {
    if (isLoading) return <LoadingState label="Loading approved model versions" />;
    if (error) {
        const presentation = crystalErrorPresentation(
            error,
            "Model versions unavailable",
            "Could not load approved model versions.",
        );
        return (
            <div role="alert" className="text-sm/5 text-destructive-deep">
                <p className="font-medium">{presentation.title}</p>
                <p className="text-muted-foreground">{presentation.description}</p>
            </div>
        );
    }
    if (!versions.length) {
        return (
            <EmptyState
                icon={<PackageOpen aria-hidden="true" />}
                title="No approved model versions"
                description="Upload, validate, and approve a model version before starting an inspection."
                action={action}
            />
        );
    }
    const groups = new Map<string, { name: string; versions: CrystalApprovedVersion[] }>();
    for (const item of versions) {
        const group = groups.get(item.model.id) ?? { name: item.model.name, versions: [] };
        group.versions.push(item);
        groups.set(item.model.id, group);
    }
    return (
        <FieldGroup>
            <Field data-disabled={disabled || undefined}>
                <FieldLabel htmlFor="crystal-model-version">Approved model version</FieldLabel>
                <NativeSelect
                    id="crystal-model-version"
                    value={value}
                    disabled={disabled}
                    onChange={(event) => onChange(event.target.value)}
                >
                    <option value="">Select a model version</option>
                    {[...groups.entries()].map(([modelId, group]) => (
                        <optgroup key={modelId} label={group.name}>
                            {group.versions.map(({ version }) => (
                                <option key={version.id} value={version.id}>
                                    Version {version.version} · {version.format}
                                </option>
                            ))}
                        </optgroup>
                    ))}
                </NativeSelect>
                <FieldDescription>Only approved versions are available for production inspections.</FieldDescription>
            </Field>
        </FieldGroup>
    );
}
