import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Database, Trash2 } from "lucide-react";
import { crystalApi, type CrystalDataset } from "@/api/crystal";
import { EmptyState } from "@/components/Feedback";
import { PageHeader, PageToolbar, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import {
    AlertDialog,
    AlertDialogClose,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { queryKeys } from "@/lib/queryKeys";
import { crystalErrorPresentation } from "../utils";
import { OperationForm, ResourceFields } from "./OperationForm";
import { resourceSchema } from "./validation";
import { DatasetActionDialog, DatasetRecords, DatasetStatus } from "./DatasetPresentation";
import { latestDatasetVersion, snapshotCounts, useDatasetVersions } from "./datasetQueries";

function DatasetCatalogRow({
    dataset,
    canWrite,
    onOpen,
    onDelete,
}: {
    dataset: CrystalDataset;
    canWrite: boolean;
    onOpen: (id: string) => void;
    onDelete: (dataset: CrystalDataset) => void;
}) {
    const versions = useDatasetVersions(dataset.id);
    const latest = latestDatasetVersion(versions.data ?? []);
    const counts = snapshotCounts(latest);
    return (
        <TableRow>
            <TableCell>
                <p className="font-medium">{dataset.name}</p>
                {dataset.description ? <p className="text-sm text-muted-foreground">{dataset.description}</p> : null}
            </TableCell>
            <TableCell>{counts.images}</TableCell>
            <TableCell>{counts.classes}</TableCell>
            <TableCell>{latest?.version ?? "—"}</TableCell>
            <TableCell>
                <CatalogVersionStatus query={versions} />
            </TableCell>
            <TableCell>
                <div className="flex items-center gap-1">
                    <Button
                        variant="outline"
                        size="sm"
                        aria-label={`Open ${dataset.name}`}
                        onClick={() => onOpen(dataset.id)}
                    >
                        Open
                    </Button>
                    {canWrite ? (
                        <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            aria-label={`Delete ${dataset.name}`}
                            onClick={() => onDelete(dataset)}
                        >
                            <Trash2 className="size-4" />
                        </Button>
                    ) : null}
                </div>
            </TableCell>
        </TableRow>
    );
}

function DeleteDatasetDialog({
    target,
    onClose,
    onConfirm,
    pending,
    error,
}: {
    target: CrystalDataset | null;
    onClose: () => void;
    onConfirm: () => void;
    pending: boolean;
    error: unknown;
}) {
    return (
        <AlertDialog open={target !== null} onOpenChange={(open) => !open && onClose()}>
            <AlertDialogContent>
                <AlertDialogTitle>Delete dataset?</AlertDialogTitle>
                <AlertDialogDescription>
                    This will permanently delete <strong>{target?.name}</strong> and all its images, classes and
                    versions. This action cannot be undone.
                </AlertDialogDescription>
                <div className="flex gap-2 justify-end">
                    <AlertDialogClose render={<Button variant="outline" />}>Cancel</AlertDialogClose>
                    <Button variant="destructive" disabled={pending} onClick={onConfirm}>
                        {pending ? "Deleting…" : "Delete"}
                    </Button>
                </div>
                {error ? (
                    <p role="alert" className="text-sm text-destructive">
                        {crystalErrorPresentation(error, "Delete failed", "Try again.").description}
                    </p>
                ) : null}
            </AlertDialogContent>
        </AlertDialog>
    );
}

function CatalogVersionStatus({ query }: { query: ReturnType<typeof useDatasetVersions> }) {
    if (query.isError)
        return (
            <Button variant="ghost" size="sm" onClick={() => void query.refetch()}>
                Retry versions
            </Button>
        );
    if (query.isLoading) return <span className="text-muted-foreground">Loading…</span>;
    const latest = latestDatasetVersion(query.data ?? []);
    return latest ? (
        <DatasetStatus status={latest.status} />
    ) : (
        <span className="text-muted-foreground">No versions</span>
    );
}

export function DatasetCatalog({
    datasets,
    canWrite,
    onOpen,
}: {
    datasets: readonly CrystalDataset[];
    canWrite: boolean;
    onOpen: (id: string) => void;
}) {
    const [search, setSearch] = useState("");
    const [deleteTarget, setDeleteTarget] = useState<CrystalDataset | null>(null);
    const queryClient = useQueryClient();
    const deleteMutation = useMutation({
        mutationFn: (datasetId: string) => crystalApi.deleteDataset(datasetId),
        onSuccess: async () => {
            setDeleteTarget(null);
            await queryClient.invalidateQueries({ queryKey: queryKeys.crystal.datasets });
        },
    });
    const filtered = datasets.filter((dataset) =>
        `${dataset.name} ${dataset.description ?? ""}`.toLowerCase().includes(search.trim().toLowerCase()),
    );
    function closeDeleteDialog() {
        setDeleteTarget(null);
        deleteMutation.reset();
    }
    return (
        <>
            <Stack gap="lg">
                <PageHeader
                    title="Datasets"
                    description="Find inspection datasets and open their images, classes and reproducible versions."
                    icon={<Database aria-hidden="true" />}
                    primaryAction={
                        canWrite ? (
                            <DatasetActionDialog
                                title="New dataset"
                                description="Name your dataset and add an optional description."
                            >
                                {(close) => (
                                    <OperationForm
                                        schema={resourceSchema}
                                        mutationFn={(input) => crystalApi.createDataset(input)}
                                        invalidate={[queryKeys.crystal.datasets]}
                                        label="Create dataset"
                                        onSuccess={(dataset) => {
                                            close();
                                            onOpen(dataset.id);
                                        }}
                                    >
                                        <ResourceFields />
                                    </OperationForm>
                                )}
                            </DatasetActionDialog>
                        ) : undefined
                    }
                />
                {datasets.length > 10 ? (
                    <PageToolbar>
                        <Input
                            aria-label="Search datasets"
                            placeholder="Search datasets"
                            type="search"
                            value={search}
                            onChange={(event) => setSearch(event.target.value)}
                        />
                    </PageToolbar>
                ) : null}
                <SectionCard
                    title="Dataset catalog"
                    description="Image and class counts describe the latest version. A dash means no snapshot count is available."
                >
                    {!filtered.length ? (
                        <EmptyState
                            icon={<Database aria-hidden="true" />}
                            title={search ? "No matching datasets" : "No datasets yet"}
                            description={
                                search
                                    ? "Try a different dataset name."
                                    : "Create a dataset to upload images or import a native dataset."
                            }
                        />
                    ) : (
                        <DatasetRecords key={search} items={filtered}>
                            {(visible) => (
                                <div className="overflow-x-auto">
                                    <Table aria-label="Dataset catalog">
                                        <TableHeader>
                                            <TableRow>
                                                {[
                                                    "Dataset",
                                                    "Images",
                                                    "Classes",
                                                    "Latest version",
                                                    "Status",
                                                    "Action",
                                                ].map((label) => (
                                                    <TableHead key={label} scope="col">
                                                        {label}
                                                    </TableHead>
                                                ))}
                                            </TableRow>
                                        </TableHeader>
                                        <TableBody>
                                            {visible.map((dataset) => (
                                                <DatasetCatalogRow
                                                    key={dataset.id}
                                                    dataset={dataset}
                                                    canWrite={canWrite}
                                                    onOpen={onOpen}
                                                    onDelete={(target) => {
                                                        deleteMutation.reset();
                                                        setDeleteTarget(target);
                                                    }}
                                                />
                                            ))}
                                        </TableBody>
                                    </Table>
                                </div>
                            )}
                        </DatasetRecords>
                    )}
                </SectionCard>
            </Stack>
            <DeleteDatasetDialog
                target={deleteTarget}
                onClose={closeDeleteDialog}
                onConfirm={() => {
                    if (deleteTarget) deleteMutation.mutate(deleteTarget.id);
                }}
                pending={deleteMutation.isPending}
                error={deleteMutation.error}
            />
        </>
    );
}
