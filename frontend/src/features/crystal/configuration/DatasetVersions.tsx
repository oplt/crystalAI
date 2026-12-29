import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { crystalApi } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { NativeDatasetImport } from "./NativeDatasetImport";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";
import { versionTag } from "./validation";
import { DatasetImages } from "./DatasetImages";
import { ResourceBoundary, ResourceList } from "./ResourceView";

const splitRatio = z.coerce.number().gt(0).lt(1);
const versionSchema = z
    .object({
        version: versionTag,
        train_ratio: splitRatio,
        validation_ratio: splitRatio,
        test_ratio: splitRatio,
        split_policy: z.enum(["group_hash", "preserve_source"]).default("group_hash"),
    })
    .refine(
        (value) => Math.abs(value.train_ratio + value.validation_ratio + value.test_ratio - 1) < 0.000001,
        "Split ratios must sum to 1.",
    );

export function DatasetVersions({ datasetId }: { datasetId: string }) {
    const versions = useQuery({
        queryKey: queryKeys.crystal.datasetVersions(datasetId),
        queryFn: ({ signal }) => crystalApi.listDatasetVersions(datasetId, signal),
    });
    const classes = useQuery({
        queryKey: queryKeys.crystal.datasetClasses(datasetId),
        queryFn: ({ signal }) => crystalApi.listDatasetClasses(datasetId, signal),
    });
    return (
        <>
            <SectionCard title="Dataset classes">
                <ResourceBoundary query={classes}>
                    <ResourceList
                        items={classes.data ?? []}
                        render={(item) => (
                            <p>
                                {item.class_id}: {item.name}
                            </p>
                        )}
                    />
                    <OperationForm
                        schema={z.object({
                            class_id: z.coerce.number().int().min(0),
                            name: z.string().trim().min(1).max(128),
                        })}
                        mutationFn={(input) => crystalApi.createDatasetClass(datasetId, input)}
                        invalidate={[queryKeys.crystal.datasetClasses(datasetId)]}
                        label="Add class"
                    >
                        <TextField name="class_id" label="Class ID" type="number" min={0} step={1} required />
                        <TextField name="name" label="Class name" required maxLength={128} />
                    </OperationForm>
                </ResourceBoundary>
            </SectionCard>
            <DatasetImages datasetId={datasetId} />
            <NativeDatasetImport datasetId={datasetId} />
            <SectionCard title="Create dataset version">
                <OperationForm
                    schema={versionSchema}
                    mutationFn={(input) => crystalApi.createDatasetVersion(datasetId, input)}
                    invalidate={[queryKeys.crystal.datasetVersions(datasetId)]}
                    label="Create dataset version"
                >
                    <TextField name="version" label="Dataset version" required maxLength={64} />
                    <RecordSelect
                        name="split_policy"
                        label="Split policy"
                        defaultValue="group_hash"
                        options={[
                            { id: "group_hash", name: "Split by production group" },
                            { id: "preserve_source", name: "Preserve source assignments" },
                        ]}
                    />
                    <TextField
                        name="train_ratio"
                        label="Training fraction"
                        type="number"
                        min={0.01}
                        max={0.99}
                        step={0.01}
                        defaultValue="0.70"
                        required
                    />
                    <TextField
                        name="validation_ratio"
                        label="Validation fraction"
                        type="number"
                        min={0.01}
                        max={0.99}
                        step={0.01}
                        defaultValue="0.15"
                        required
                    />
                    <TextField
                        name="test_ratio"
                        label="Test fraction"
                        type="number"
                        min={0.01}
                        max={0.99}
                        step={0.01}
                        defaultValue="0.15"
                        required
                    />
                    <p className="text-sm text-muted-foreground">
                        Fractions must total 1. Dataset versions snapshot images and labels with a reproducible split.
                    </p>
                </OperationForm>
            </SectionCard>
            <SectionCard title="Dataset versions">
                <ResourceBoundary query={versions}>
                    <ResourceList
                        items={versions.data ?? []}
                        render={(version) => (
                            <>
                                <p>
                                    {version.version} — {version.status}
                                </p>
                                <p className="text-sm">
                                    Train {version.train_count}, validation {version.validation_count}, test{" "}
                                    {version.test_count}
                                </p>
                                {version.validation_error ? <p role="alert">{version.validation_error}</p> : null}
                                {version.status !== "published" && version.status !== "rejected" ? (
                                    <OperationForm
                                        schema={z.object({})}
                                        mutationFn={() => crystalApi.publishDatasetVersion(version.id)}
                                        invalidate={[queryKeys.crystal.datasetVersions(datasetId)]}
                                        label={`Publish dataset ${version.version}`}
                                    >
                                        <p className="text-sm">Publish this immutable dataset snapshot.</p>
                                    </OperationForm>
                                ) : null}
                            </>
                        )}
                    />
                </ResourceBoundary>
            </SectionCard>
        </>
    );
}
