import { useState } from "react";
import { Database } from "lucide-react";
import { crystalApi, type CrystalDataset } from "@/api/crystal";
import { EmptyState } from "@/components/Feedback";
import { PageHeader, PageToolbar, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, ResourceFields } from "./OperationForm";
import { resourceSchema } from "./validation";
import { DatasetActionDialog, DatasetRecords, DatasetStatus } from "./DatasetPresentation";
import { latestDatasetVersion, snapshotCounts, useDatasetVersions } from "./datasetQueries";

function DatasetCatalogRow({ dataset, onOpen }: { dataset: CrystalDataset; onOpen: (id: string) => void }) {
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
                <Button
                    variant="outline"
                    size="sm"
                    aria-label={`Open ${dataset.name}`}
                    onClick={() => onOpen(dataset.id)}
                >
                    Open
                </Button>
            </TableCell>
        </TableRow>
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
    const filtered = datasets.filter((dataset) =>
        `${dataset.name} ${dataset.description ?? ""}`.toLowerCase().includes(search.trim().toLowerCase()),
    );
    return (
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
                                            {["Dataset", "Images", "Classes", "Latest version", "Status", "Action"].map(
                                                (label) => (
                                                    <TableHead key={label} scope="col">
                                                        {label}
                                                    </TableHead>
                                                ),
                                            )}
                                        </TableRow>
                                    </TableHeader>
                                    <TableBody>
                                        {visible.map((dataset) => (
                                            <DatasetCatalogRow key={dataset.id} dataset={dataset} onOpen={onOpen} />
                                        ))}
                                    </TableBody>
                                </Table>
                            </div>
                        )}
                    </DatasetRecords>
                )}
            </SectionCard>
        </Stack>
    );
}
