import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { crystalApi, type CrystalDatasetVersion, type CrystalDatasetClass } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";
import { ResourceBoundary } from "./ResourceView";
import { DatasetActionDialog, DatasetRecords } from "./DatasetPresentation";
import { latestDatasetVersion, useDatasetVersions } from "./datasetQueries";
import { snapshotClasses } from "./datasetSnapshot";

const classSchema = z.object({ class_id: z.coerce.number().int().min(0), name: z.string().trim().min(1).max(128) });

function classRows(
    source: string,
    version: CrystalDatasetVersion | undefined,
    classes: readonly CrystalDatasetClass[],
) {
    if (source === "snapshot") return snapshotClasses(version?.manifest_json ?? {});
    return classes.map((item) => ({ id: item.id, classId: item.class_id, name: item.name }));
}

export function DatasetClasses({ datasetId, canWrite }: { datasetId: string; canWrite: boolean }) {
    const [source, setSource] = useState("");
    const classes = useQuery({
        queryKey: queryKeys.crystal.datasetClasses(datasetId),
        queryFn: ({ signal }) => crystalApi.listDatasetClasses(datasetId, signal),
    });
    const versions = useDatasetVersions(datasetId);
    const latest = latestDatasetVersion(versions.data ?? []);
    const activeSource = source || (latest ? "snapshot" : "working");
    const rows = classRows(activeSource, latest, classes.data ?? []);
    return (
        <SectionCard
            title="Classes"
            description="Version classes are read-only. Add editable classes for your next snapshot."
            action={
                canWrite ? (
                    <DatasetActionDialog
                        title="Add class"
                        description="Add a class to the editable dataset. Existing version labels stay unchanged."
                    >
                        {(close) => (
                            <OperationForm
                                schema={classSchema}
                                mutationFn={(input) => crystalApi.createDatasetClass(datasetId, input)}
                                invalidate={[queryKeys.crystal.datasetClasses(datasetId)]}
                                label="Add class"
                                onSuccess={() => {
                                    close();
                                    setSource("working");
                                }}
                            >
                                <TextField name="class_id" label="Class ID" type="number" min={0} step={1} required />
                                <TextField name="name" label="Class name" required maxLength={128} />
                            </OperationForm>
                        )}
                    </DatasetActionDialog>
                ) : undefined
            }
        >
            <ResourceBoundary query={versions}>
                <ResourceBoundary query={classes}>
                    <div className="space-y-4">
                        {latest ? (
                            <RecordSelect
                                name="class_source"
                                label="Class source"
                                value={activeSource}
                                onChange={(event) => setSource(event.target.value)}
                                options={[
                                    { id: "snapshot", name: `Version: ${latest.version}` },
                                    { id: "working", name: "Editable classes" },
                                ]}
                            />
                        ) : null}
                        {rows.length ? (
                            <DatasetRecords key={activeSource} items={rows}>
                                {(visible) => (
                                    <div className="overflow-x-auto">
                                        <Table aria-label="Dataset classes">
                                            <TableHeader>
                                                <TableRow>
                                                    <TableHead scope="col">Class ID</TableHead>
                                                    <TableHead scope="col">Name</TableHead>
                                                </TableRow>
                                            </TableHeader>
                                            <TableBody>
                                                {visible.map((item) => (
                                                    <TableRow key={item.id}>
                                                        <TableCell>{item.classId}</TableCell>
                                                        <TableCell>{item.name}</TableCell>
                                                    </TableRow>
                                                ))}
                                            </TableBody>
                                        </Table>
                                    </div>
                                )}
                            </DatasetRecords>
                        ) : (
                            <p className="text-sm text-muted-foreground">
                                {activeSource === "snapshot"
                                    ? "No class records are available in this version."
                                    : "No classes yet. Add a class if your task needs labels, or import existing labels from Versions."}
                            </p>
                        )}
                    </div>
                </ResourceBoundary>
            </ResourceBoundary>
        </SectionCard>
    );
}
