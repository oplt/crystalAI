import { z } from "zod";
import { crystalApi } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";

const schema = z.object({
    file: z.custom<File>((value) => value instanceof File && value.size > 0, "Choose a ZIP archive."),
    source_format: z.enum(["mvtec", "mot"]),
    version: z.string().trim().min(1).max(64),
    license_metadata: z.string().default("{}"),
});

export function NativeDatasetImport({ datasetId }: { datasetId: string }) {
    return (
        <SectionCard title="Import native dataset">
            <OperationForm
                schema={schema}
                mutationFn={(input) => crystalApi.importNativeDataset(datasetId, input)}
                invalidate={[queryKeys.crystal.datasetVersions(datasetId)]}
                label="Import dataset version"
            >
                <RecordSelect
                    name="source_format"
                    label="Source format"
                    defaultValue="mvtec"
                    required
                    options={[
                        { id: "mvtec", name: "MVTec anomaly folders" },
                        { id: "mot", name: "MOTChallenge sequences" },
                    ]}
                />
                <TextField name="version" label="Imported version" required maxLength={64} />
                <TextField name="file" label="Dataset ZIP archive" type="file" accept=".zip" required />
                <TextField name="license_metadata" label="License metadata (JSON)" defaultValue="{}" />
                <p className="text-sm text-muted-foreground">
                    Place source folders at the ZIP root. Official test partitions are preserved. Imports create an
                    immutable version with managed images and masks.
                </p>
            </OperationForm>
        </SectionCard>
    );
}
