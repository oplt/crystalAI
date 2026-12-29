import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { crystalApi, type CrystalDatasetVersion } from "@/api/crystal";
import type { DatasetItemResponse } from "@/lib/generated/types";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";
import { ResourceBoundary } from "./ResourceView";
import { imageSchema } from "./validation";
import { DatasetActionDialog, DatasetRecords } from "./DatasetPresentation";
import { latestDatasetVersion, useDatasetVersions } from "./datasetQueries";
import { snapshotImages, type DatasetImageRow } from "./datasetSnapshot";

function ImageTable({ rows }: { rows: readonly DatasetImageRow[] }) {
    return (
        <DatasetRecords items={rows}>
            {(visible) => (
                <div className="overflow-x-auto">
                    <Table aria-label="Dataset images">
                        <TableHeader>
                            <TableRow>
                                {["Image", "Production run", "Split", "Annotations"].map((label) => (
                                    <TableHead key={label} scope="col">
                                        {label}
                                    </TableHead>
                                ))}
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {visible.map((image) => (
                                <TableRow key={image.id}>
                                    <TableCell className="break-all">{image.filename}</TableCell>
                                    <TableCell className="break-all">{image.run}</TableCell>
                                    <TableCell>{image.split}</TableCell>
                                    <TableCell>{image.annotations ?? "—"}</TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </div>
            )}
        </DatasetRecords>
    );
}

function imageRows(source: string, version: CrystalDatasetVersion | undefined, items: readonly DatasetItemResponse[]) {
    if (source === "snapshot") return snapshotImages(version?.manifest_json ?? {});
    return items.map((item) => ({
        id: item.id,
        filename: item.filename,
        run: item.sequence_key ?? "—",
        split: item.split ?? "Unassigned",
        annotations: item.annotations_json.length,
    }));
}

export function DatasetImages({ datasetId, canWrite = true }: { datasetId: string; canWrite?: boolean }) {
    const [source, setSource] = useState("");
    const items = useQuery({
        queryKey: queryKeys.crystal.datasetItems(datasetId),
        queryFn: ({ signal }) => crystalApi.listDatasetItems(datasetId, signal),
    });
    const versions = useDatasetVersions(datasetId);
    const latest = latestDatasetVersion(versions.data ?? []);
    const activeSource = source || (latest ? "snapshot" : "working");
    const rows = imageRows(activeSource, latest, items.data ?? []);
    return (
        <SectionCard
            title="Images"
            description="Browse a version snapshot or manage editable images for a future version."
            action={
                canWrite ? (
                    <DatasetActionDialog
                        title="Upload image"
                        description="Add one image to the editable dataset. Existing versions stay unchanged."
                    >
                        {(close) => (
                            <OperationForm
                                schema={imageSchema.extend({
                                    sequence_key: z.string().trim().min(1, "Production run is required.").max(128),
                                })}
                                mutationFn={({ file, sequence_key }) =>
                                    crystalApi.uploadDatasetItem(datasetId, file, sequence_key)
                                }
                                invalidate={[queryKeys.crystal.datasetItems(datasetId)]}
                                label="Upload image"
                                onSuccess={() => {
                                    close();
                                    setSource("working");
                                }}
                            >
                                <TextField
                                    name="file"
                                    label="Dataset image"
                                    type="file"
                                    accept=".png,.jpg,.jpeg,.bmp,.webp"
                                    required
                                />
                                <TextField name="sequence_key" label="Production run" required maxLength={128} />
                                <p className="text-sm text-muted-foreground">
                                    Use the same ID for related frames so they can be kept in the same split.
                                </p>
                                <p className="text-sm text-muted-foreground">
                                    Images are uploaded without annotations. This form does not provide an annotation
                                    editor.
                                </p>
                            </OperationForm>
                        )}
                    </DatasetActionDialog>
                ) : undefined
            }
        >
            <ResourceBoundary query={versions}>
                <ResourceBoundary query={items}>
                    <div className="space-y-4">
                        {latest ? (
                            <RecordSelect
                                name="image_source"
                                label="Image source"
                                value={activeSource}
                                onChange={(event) => setSource(event.target.value)}
                                options={[
                                    { id: "snapshot", name: `Version: ${latest.version}` },
                                    { id: "working", name: "Editable images" },
                                ]}
                            />
                        ) : null}
                        <p className="text-sm text-muted-foreground">
                            Imported images belong to their immutable version. Uploads are editable inputs for a new
                            snapshot.
                        </p>
                        {rows.length ? (
                            <ImageTable key={activeSource} rows={rows} />
                        ) : (
                            <p className="text-sm text-muted-foreground">
                                {activeSource === "snapshot"
                                    ? "No image records are available in this version."
                                    : "No editable images yet. Upload an image, or import a native dataset from Versions."}
                            </p>
                        )}
                    </div>
                </ResourceBoundary>
            </ResourceBoundary>
        </SectionCard>
    );
}
