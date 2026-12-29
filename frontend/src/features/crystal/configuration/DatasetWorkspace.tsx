import { Database } from "lucide-react";
import type { CrystalDataset } from "@/api/crystal";
import { Inline, PageHeader, PageTabs, Stack, TabsPanel } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { DatasetImages } from "./DatasetImages";
import { DatasetClasses } from "./DatasetClasses";
import { DatasetVersions } from "./DatasetVersions";
import { DatasetStatus } from "./DatasetPresentation";
import { latestDatasetVersion, snapshotCounts, useDatasetVersions } from "./datasetQueries";
import { ResourceBoundary } from "./ResourceView";

const tabs = [
    { value: "overview", label: "Overview" },
    { value: "images", label: "Images" },
    { value: "classes", label: "Classes" },
    { value: "versions", label: "Versions" },
];

function DatasetOverview({
    datasetId,
    canWrite,
    onTab,
}: {
    datasetId: string;
    canWrite: boolean;
    onTab: (tab: string, versionId?: string) => void;
}) {
    const versions = useDatasetVersions(datasetId);
    const latest = latestDatasetVersion(versions.data ?? []);
    const counts = snapshotCounts(latest);
    return (
        <ResourceBoundary query={versions}>
            {latest ? (
                <SectionCard
                    title="Latest version"
                    action={<Button onClick={() => onTab("versions", latest.id)}>View version</Button>}
                >
                    <Stack gap="md">
                        <Inline>
                            <p className="text-lg font-medium">{latest.version}</p>
                            <DatasetStatus status={latest.status} />
                        </Inline>
                        <Inline gap="lg">
                            <p>Training: {latest.train_count}</p>
                            <p>Validation: {latest.validation_count}</p>
                            <p>Test: {latest.test_count}</p>
                        </Inline>
                        <p className="text-sm text-muted-foreground">
                            {counts.images} images · {counts.classes} classes in this reproducible snapshot.
                        </p>
                        <p className="text-sm text-muted-foreground">
                            {latest.status === "published"
                                ? "Published versions are immutable and can be used for training."
                                : "Review and publish this version before using it for training."}
                        </p>
                    </Stack>
                </SectionCard>
            ) : (
                <SectionCard
                    title="Prepare your dataset"
                    description="Choose the path that fits your data. Native imports can create a version directly."
                >
                    <Stack gap="md">
                        <ol className="list-decimal space-y-3 pl-5 text-sm">
                            <li>Add classes if your task needs them.</li>
                            <li>Upload images, or import a native dataset with its existing labels and partitions.</li>
                            <li>Create and publish a version when the editable data is ready.</li>
                        </ol>
                        {canWrite ? (
                            <Inline>
                                <Button onClick={() => onTab("versions")}>Import native dataset</Button>
                                <Button variant="outline" onClick={() => onTab("images")}>
                                    Add images
                                </Button>
                                <Button variant="outline" onClick={() => onTab("classes")}>
                                    Add classes
                                </Button>
                            </Inline>
                        ) : null}
                    </Stack>
                </SectionCard>
            )}
        </ResourceBoundary>
    );
}

export function DatasetWorkspace({
    dataset,
    tab,
    versionId,
    canWrite,
    onBack,
    onTab,
}: {
    dataset: CrystalDataset;
    tab: string;
    versionId: string | null;
    canWrite: boolean;
    onBack: () => void;
    onTab: (tab: string, versionId?: string) => void;
}) {
    const activeTab = tabs.some((item) => item.value === tab) ? tab : "overview";
    return (
        <Stack gap="lg">
            <nav aria-label="Breadcrumb">
                <Inline>
                    <Button variant="link" onClick={onBack}>
                        Datasets
                    </Button>
                    <span aria-hidden="true">/</span>
                    <span aria-current="page" className="break-words text-sm">
                        {dataset.name}
                    </span>
                </Inline>
            </nav>
            <PageHeader
                title={dataset.name}
                description={dataset.description ?? undefined}
                icon={<Database aria-hidden="true" />}
            />
            <PageTabs value={activeTab} onChange={(value) => onTab(value)} tabs={tabs} ariaLabel="Dataset sections">
                <TabsPanel value="overview">
                    {activeTab === "overview" ? (
                        <DatasetOverview datasetId={dataset.id} canWrite={canWrite} onTab={onTab} />
                    ) : null}
                </TabsPanel>
                <TabsPanel value="images">
                    {activeTab === "images" ? <DatasetImages datasetId={dataset.id} canWrite={canWrite} /> : null}
                </TabsPanel>
                <TabsPanel value="classes">
                    {activeTab === "classes" ? <DatasetClasses datasetId={dataset.id} canWrite={canWrite} /> : null}
                </TabsPanel>
                <TabsPanel value="versions">
                    {activeTab === "versions" ? (
                        <DatasetVersions datasetId={dataset.id} canWrite={canWrite} selectedVersionId={versionId} />
                    ) : null}
                </TabsPanel>
            </PageTabs>
        </Stack>
    );
}
