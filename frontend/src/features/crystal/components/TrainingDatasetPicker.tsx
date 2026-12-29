import { Link } from "react-router-dom";
import { Inline } from "@/components/PageLayout";
import { FormGrid } from "@/components/ui/FormGrid";
import { RecordSelect } from "../configuration/OperationForm";
import { ResourceBoundary } from "../configuration/ResourceView";
import type { useTrainingDataset } from "../hooks/useTrainingDataset";
import { trainingTaskLabel, versionTask } from "./trainingUtils";

export function TrainingDatasetPicker({ selection }: { selection: ReturnType<typeof useTrainingDataset> }) {
    const { datasets, versions, published, version, datasetId, selectDataset, selectVersion } = selection;
    return (
        <ResourceBoundary query={datasets}>
            <ResourceBoundary query={versions}>
                <div className="space-y-4">
                    <FormGrid columns="2" className="sm:grid-cols-2">
                        <RecordSelect
                            name="dataset"
                            label="Dataset"
                            options={datasets.data ?? []}
                            value={datasetId}
                            onChange={(event) => selectDataset(event.target.value)}
                        />
                        <RecordSelect
                            name="dataset_version_id"
                            label="Published dataset version"
                            options={published.map((item) => ({ id: item.id, name: item.version }))}
                            value={version?.id ?? ""}
                            onChange={(event) => selectVersion(event.target.value)}
                        />
                    </FormGrid>
                    {version ? (
                        <div className="space-y-2 rounded-sm border border-border p-3 text-sm">
                            <p className="font-medium">
                                {trainingTaskLabel(versionTask(version))} · Published snapshot
                            </p>
                            <Inline gap="md">
                                <p>Training: {version.train_count}</p>
                                <p>Validation: {version.validation_count}</p>
                                <p>Test: {version.test_count}</p>
                            </Inline>
                        </div>
                    ) : (
                        <p className="text-sm text-muted-foreground">
                            No published detection or anomaly versions are available.{" "}
                            <Link
                                className="content-link"
                                to={
                                    datasetId
                                        ? `/crystal/datasets?dataset=${encodeURIComponent(datasetId)}&tab=versions`
                                        : "/crystal/datasets"
                                }
                            >
                                Open datasets
                            </Link>{" "}
                            to prepare and publish a version.
                        </p>
                    )}
                </div>
            </ResourceBoundary>
        </ResourceBoundary>
    );
}
