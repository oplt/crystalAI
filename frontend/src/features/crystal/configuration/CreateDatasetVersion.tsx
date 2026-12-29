import { useState } from "react";
import { z } from "zod";
import { crystalApi } from "@/api/crystal";
import { FormGrid } from "@/components/ui/FormGrid";
import { queryKeys } from "@/lib/queryKeys";
import { DatasetActionDialog } from "./DatasetPresentation";
import { OperationForm, RecordSelect, TextField } from "./OperationForm";
import { versionTag } from "./validation";

const percentage = z.coerce.number().gt(0).lt(100);
const schema = z
    .object({
        version: versionTag,
        split_policy: z.enum(["group_hash", "preserve_source"]),
        train_percent: percentage.default(70),
        validation_percent: percentage.default(15),
        test_percent: percentage.default(15),
    })
    .refine(
        (value) =>
            value.split_policy === "preserve_source" ||
            Math.abs(value.train_percent + value.validation_percent + value.test_percent - 100) < 0.000001,
        "Split percentages must total 100%.",
    )
    .transform(({ train_percent, validation_percent, test_percent, ...rest }) => ({
        ...rest,
        train_ratio: train_percent / 100,
        validation_ratio: validation_percent / 100,
        test_ratio: test_percent / 100,
    }));

function VersionForm({ datasetId, onSuccess }: { datasetId: string; onSuccess: () => void }) {
    const [policy, setPolicy] = useState("group_hash");
    const [splits, setSplits] = useState({ train: "70", validation: "15", test: "15" });
    const values = Object.values(splits).map(Number);
    const total = values.reduce((sum, value) => sum + value, 0);
    const valid = values.every((value) => value > 0 && value < 100) && Math.abs(total - 100) < 0.000001;
    const preserve = policy === "preserve_source";
    return (
        <OperationForm
            schema={schema}
            mutationFn={(input) => crystalApi.createDatasetVersion(datasetId, input)}
            invalidate={[queryKeys.crystal.datasetVersions(datasetId)]}
            label="Create dataset version"
            onSuccess={onSuccess}
            submitDisabled={!preserve && !valid}
        >
            <TextField name="version" label="Dataset version" required maxLength={64} />
            <RecordSelect
                name="split_policy"
                label="Split policy"
                value={policy}
                onChange={(event) => setPolicy(event.target.value)}
                options={[
                    { id: "group_hash", name: "Split by production group" },
                    { id: "preserve_source", name: "Preserve source assignments" },
                ]}
            />
            {!preserve ? (
                <FormGrid columns="3">
                    {(
                        [
                            ["train", "Training (%)"],
                            ["validation", "Validation (%)"],
                            ["test", "Test (%)"],
                        ] as const
                    ).map(([key, label]) => (
                        <TextField
                            key={key}
                            name={`${key}_percent`}
                            label={label}
                            type="number"
                            min={0.01}
                            max={99.99}
                            step="any"
                            required
                            value={splits[key]}
                            onChange={(event) => setSplits({ ...splits, [key]: event.target.value })}
                        />
                    ))}
                </FormGrid>
            ) : null}
            {!preserve && !valid ? (
                <p role="alert" className="text-sm text-destructive">
                    Split percentages must total 100%, with each split greater than 0%. Current total: {total}%.
                </p>
            ) : null}
            <div className="space-y-2 rounded-sm border border-border p-4 text-sm" aria-label="Version review">
                <p className="font-medium">Review snapshot</p>
                <p>
                    {preserve
                        ? "Preserve existing source assignments. Images keep their assigned split."
                        : `Split by production group: training ${splits.train}%, validation ${splits.validation}%, test ${splits.test}%.`}
                </p>
                <p className="text-muted-foreground">
                    Creates a reproducible, unpublished snapshot of the editable images and labels. Review and publish
                    it before training. Group sizes may make the final image counts differ from the requested
                    percentages.
                </p>
            </div>
        </OperationForm>
    );
}

export function CreateDatasetVersion({ datasetId }: { datasetId: string }) {
    return (
        <DatasetActionDialog
            title="Create version"
            description="Snapshot the editable dataset with a reproducible split policy."
        >
            {(close) => <VersionForm datasetId={datasetId} onSuccess={close} />}
        </DatasetActionDialog>
    );
}
