import { z } from "zod";
import type { CrystalDatasetVersion } from "@/api/crystal";
import { crystalApi } from "@/api/crystal";
import { Inline, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { CreateDatasetVersion } from "./CreateDatasetVersion";
import { DatasetActionDialog, DatasetRecords, DatasetStatus } from "./DatasetPresentation";
import { useDatasetVersions } from "./datasetQueries";
import { NativeDatasetImport } from "./NativeDatasetImport";
import { OperationForm } from "./OperationForm";
import { ResourceBoundary } from "./ResourceView";

function DatasetVersionRecord({
    version,
    canWrite,
    selected,
}: {
    version: CrystalDatasetVersion;
    canWrite: boolean;
    selected: boolean;
}) {
    return (
        <article className="space-y-4 rounded-sm border border-border p-4" aria-label={version.version}>
            <Inline justify="between">
                <h3 className="text-base font-medium">{version.version}</h3>
                <DatasetStatus status={version.status} />
            </Inline>
            <Inline gap="lg">
                <p>Training: {version.train_count}</p>
                <p>Validation: {version.validation_count}</p>
                <p>Test: {version.test_count}</p>
            </Inline>
            {version.validation_error ? (
                <p role="alert" className="text-sm text-destructive">
                    {version.validation_error}
                </p>
            ) : null}
            <details open={selected || undefined} className="text-sm">
                <summary className="cursor-pointer font-medium">Version details</summary>
                <dl className="mt-3 space-y-3 break-all">
                    <div>
                        <dt className="text-muted-foreground">Version ID</dt>
                        <dd>{version.id}</dd>
                    </div>
                    <div>
                        <dt className="text-muted-foreground">Checksum</dt>
                        <dd>{version.checksum}</dd>
                    </div>
                    <div>
                        <dt className="text-muted-foreground">Created</dt>
                        <dd>{new Date(version.created_at).toLocaleString()}</dd>
                    </div>
                </dl>
            </details>
            {version.status === "published" ? (
                <p className="text-sm text-muted-foreground">
                    Published and immutable. Use this version ID when creating a training job for a supported task.
                </p>
            ) : canWrite && version.status === "validated" ? (
                <OperationForm
                    schema={z.object({})}
                    mutationFn={() => crystalApi.publishDatasetVersion(version.id)}
                    invalidate={[queryKeys.crystal.datasetVersions(version.dataset_id)]}
                    label={`Publish dataset ${version.version}`}
                >
                    <p className="text-sm text-muted-foreground">
                        Publish this validated snapshot to make it available for training. Published versions are
                        immutable.
                    </p>
                </OperationForm>
            ) : (
                <p className="text-sm text-muted-foreground">This version has not been published.</p>
            )}
        </article>
    );
}

export function DatasetVersions({
    datasetId,
    canWrite = true,
    selectedVersionId = null,
}: {
    datasetId: string;
    canWrite?: boolean;
    selectedVersionId?: string | null;
}) {
    const versions = useDatasetVersions(datasetId);
    const sorted = [...(versions.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
    const ordered = selectedVersionId
        ? [
              ...sorted.filter((item) => item.id === selectedVersionId),
              ...sorted.filter((item) => item.id !== selectedVersionId),
          ]
        : sorted;
    return (
        <SectionCard
            title="Versions"
            description="Reproducible snapshots keep their own images, labels and split assignments."
            action={
                canWrite ? (
                    <Inline>
                        <DatasetActionDialog
                            title="Import native dataset"
                            description="Import a labeled source archive as a new immutable version."
                            variant="outline"
                        >
                            {(close) => <NativeDatasetImport datasetId={datasetId} onSuccess={close} />}
                        </DatasetActionDialog>
                        <CreateDatasetVersion datasetId={datasetId} />
                    </Inline>
                ) : undefined
            }
        >
            <ResourceBoundary query={versions}>
                {ordered.length ? (
                    <DatasetRecords items={ordered}>
                        {(visible) => (
                            <Stack gap="md">
                                {visible.map((version) => (
                                    <DatasetVersionRecord
                                        key={version.id}
                                        version={version}
                                        canWrite={canWrite}
                                        selected={selectedVersionId === version.id}
                                    />
                                ))}
                            </Stack>
                        )}
                    </DatasetRecords>
                ) : (
                    <p className="text-sm text-muted-foreground">
                        No versions yet. Create a version from editable data, or import a native dataset with existing
                        labels.
                    </p>
                )}
            </ResourceBoundary>
        </SectionCard>
    );
}
