import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { crystalApi } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, TextField } from "./OperationForm";
import { ResourceBoundary, ResourceList } from "./ResourceView";
import { imageSchema } from "./validation";

export function DatasetImages({ datasetId }: { datasetId: string }) {
    const items = useQuery({
        queryKey: queryKeys.crystal.datasetItems(datasetId),
        queryFn: ({ signal }) => crystalApi.listDatasetItems(datasetId, signal),
    });
    return (
        <SectionCard title="Dataset images">
            <ResourceBoundary query={items}>
                <ResourceList
                    items={items.data ?? []}
                    render={(item) => (
                        <p>
                            {item.filename} — {item.annotations_json.length} annotations
                        </p>
                    )}
                />
                <OperationForm
                    schema={imageSchema.extend({
                        sequence_key: z.string().trim().min(1, "Production run is required.").max(128),
                    })}
                    mutationFn={({ file, sequence_key }) => crystalApi.uploadDatasetItem(datasetId, file, sequence_key)}
                    invalidate={[queryKeys.crystal.datasetItems(datasetId)]}
                    label="Upload dataset image"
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
                        Use the same run identifier for related frames so they stay in the same data split.
                    </p>
                    <p className="text-sm text-muted-foreground">
                        Images are uploaded without annotations as background examples. This form does not provide an
                        annotation editor.
                    </p>
                </OperationForm>
            </ResourceBoundary>
        </SectionCard>
    );
}
