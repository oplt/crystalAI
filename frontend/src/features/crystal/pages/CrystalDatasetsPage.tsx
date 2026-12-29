import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { crystalApi } from "@/api/crystal";
import { PageShell } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { DatasetCatalog } from "../configuration/DatasetCatalog";
import { DatasetWorkspace } from "../configuration/DatasetWorkspace";
import { ResourceBoundary } from "../configuration/ResourceView";

export default function CrystalDatasetsPage() {
    const [params, setParams] = useSearchParams();
    const datasets = useQuery({
        queryKey: queryKeys.crystal.datasets,
        queryFn: ({ signal }) => crystalApi.listDatasets(signal),
    });
    const overview = useQuery({
        queryKey: queryKeys.crystal.overview(),
        queryFn: ({ signal }) => crystalApi.overview(signal),
    });
    const selected = datasets.data?.find((dataset) => dataset.id === params.get("dataset"));
    const canWrite = overview.data?.role === "owner" || overview.data?.role === "editor";
    function openDataset(id: string) {
        setParams({ dataset: id });
    }
    return (
        <PageShell width="wide">
            <ResourceBoundary query={overview}>
                <ResourceBoundary query={datasets}>
                    {selected ? (
                        <DatasetWorkspace
                            key={selected.id}
                            dataset={selected}
                            canWrite={canWrite}
                            tab={params.get("tab") ?? "overview"}
                            versionId={params.get("version")}
                            onBack={() => setParams({})}
                            onTab={(tab, versionId) =>
                                setParams({ dataset: selected.id, tab, ...(versionId ? { version: versionId } : {}) })
                            }
                        />
                    ) : params.has("dataset") ? (
                        <div className="space-y-4">
                            <h1 className="text-xl font-semibold">Dataset not found</h1>
                            <p className="text-sm text-muted-foreground">
                                This dataset may have been removed or is unavailable in this workspace.
                            </p>
                            <Button variant="outline" onClick={() => setParams({})}>
                                Back to datasets
                            </Button>
                        </div>
                    ) : (
                        <DatasetCatalog datasets={datasets.data ?? []} canWrite={canWrite} onOpen={openDataset} />
                    )}
                </ResourceBoundary>
            </ResourceBoundary>
        </PageShell>
    );
}
