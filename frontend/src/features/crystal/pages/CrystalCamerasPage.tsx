import { useQuery } from "@tanstack/react-query";
import { Camera } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";

export default function CrystalCamerasPage() {
    const cameras = useQuery({
        queryKey: ["crystal", "cameras"],
        queryFn: ({ signal }) => crystalApi.listCameras(undefined, signal),
    });
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader
                    title="Cameras"
                    description="Independent camera and runtime operations."
                    icon={<Camera aria-hidden="true" />}
                />
                <QueryBoundary
                    isLoading={cameras.isLoading}
                    isError={cameras.isError}
                    error={cameras.error}
                    errorTitle="Cameras unavailable"
                    onRetry={() => void cameras.refetch()}
                    loadingFallback={<LoadingState label="Loading cameras" />}
                >
                    {cameras.data?.length ? (
                        <SectionCard title="Configured cameras">
                            {cameras.data.map((camera) => (
                                <p key={camera.id} className="text-sm">
                                    {camera.name} - {camera.source_type}
                                </p>
                            ))}
                        </SectionCard>
                    ) : (
                        <EmptyState
                            icon={<Camera aria-hidden="true" />}
                            title="No cameras"
                            description="Register a camera runtime to begin."
                        />
                    )}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
