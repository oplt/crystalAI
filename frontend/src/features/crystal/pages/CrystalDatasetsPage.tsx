import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Database } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { DatasetVersions } from "../configuration/DatasetVersions";
import { OperationForm, RecordSelect, ResourceFields } from "../configuration/OperationForm";
import { resourceSchema } from "../configuration/validation";
import { ResourceBoundary, ResourceList, ResourcePage } from "../configuration/ResourceView";

export default function CrystalDatasetsPage() {
    const [selected, setSelected] = useState("");
    const datasets = useQuery({
        queryKey: queryKeys.crystal.datasets,
        queryFn: ({ signal }) => crystalApi.listDatasets(signal),
    });
    const activeId = datasets.data?.some((item) => item.id === selected) ? selected : (datasets.data?.[0]?.id ?? "");
    return (
        <ResourcePage
            title="Datasets"
            description="Collect inspection images, define classes and publish reproducible dataset snapshots."
            icon={Database}
        >
            <ResourceBoundary query={datasets}>
                <ResponsiveCardGrid columns={2}>
                    <SectionCard title="Create dataset">
                        <OperationForm
                            schema={resourceSchema}
                            mutationFn={crystalApi.createDataset}
                            invalidate={[queryKeys.crystal.datasets]}
                            label="Create dataset"
                            onSuccess={(dataset) => setSelected(dataset.id)}
                        >
                            <ResourceFields />
                        </OperationForm>
                    </SectionCard>
                    <SectionCard title="Dataset catalog">
                        <ResourceList items={datasets.data ?? []} render={(dataset) => <p>{dataset.name}</p>} />
                        <RecordSelect
                            name="dataset"
                            label="Dataset to configure"
                            options={datasets.data ?? []}
                            value={activeId}
                            onChange={(event) => setSelected(event.target.value)}
                        />
                    </SectionCard>
                </ResponsiveCardGrid>
                {activeId ? <DatasetVersions key={activeId} datasetId={activeId} /> : null}
            </ResourceBoundary>
        </ResourcePage>
    );
}
