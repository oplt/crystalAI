import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, ExternalLink, Play, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { SectionCard } from "@/components/Section";
import { Skeleton } from "@/components/ui/skeleton";
import { notify } from "@/lib/notify";
import { getQueryErrorMessage } from "@/lib/queryErrors";
import { queryKeys } from "@/lib/queryKeys";
import {
    getDevelopmentServices,
    getDevelopmentWorkers,
    setDevelopmentService,
    setDevelopmentWorker,
    type DevelopmentService,
    type DevelopmentWorker,
} from "./api";
import { openExternalUrl } from "./urlBuilders";

const GRAFANA_URL = "http://127.0.0.1:13000";

// eslint-disable-next-line complexity
export function DevelopmentServicesPanel() {
    const client = useQueryClient();
    const servicesQuery = useQuery({
        queryKey: queryKeys.observability.developmentServices,
        queryFn: ({ signal }) => getDevelopmentServices({ signal }),
        refetchInterval: 5_000,
    });
    const workersQuery = useQuery({
        queryKey: queryKeys.observability.developmentWorkers,
        queryFn: ({ signal }) => getDevelopmentWorkers({ signal }),
        refetchInterval: 5_000,
    });
    const serviceMutation = useMutation({
        mutationFn: async ({
            service,
            action,
        }: {
            service: DevelopmentService["service"] | "all";
            action: "start" | "stop";
        }) => {
            if (service === "all") {
                if (action === "start") return setDevelopmentService("grafana", "start");
                await setDevelopmentService("grafana", "stop");
                await setDevelopmentService("tempo", "stop");
                return setDevelopmentService("prometheus", "stop");
            }
            return setDevelopmentService(service, action);
        },
        onSuccess: async () => {
            await client.invalidateQueries({ queryKey: queryKeys.observability.developmentServices });
        },
        onError: (error) =>
            notify({
                message: getQueryErrorMessage(error, "Failed to update development service."),
                severity: "error",
            }),
    });
    const workerMutation = useMutation({
        mutationFn: ({ profile, action }: { profile: DevelopmentWorker["profile"]; action: "start" | "stop" }) =>
            setDevelopmentWorker(profile, action),
        onSuccess: async () => {
            await client.invalidateQueries({ queryKey: queryKeys.observability.developmentWorkers });
        },
        onError: (error) =>
            notify({
                message: getQueryErrorMessage(error, "Failed to update development worker."),
                severity: "error",
            }),
    });

    const monitoringBusy = serviceMutation.isPending;
    const grafana = servicesQuery.data?.services.find((item) => item.service === "grafana");
    const prometheus = servicesQuery.data?.services.find((item) => item.service === "prometheus");
    const tempo = servicesQuery.data?.services.find((item) => item.service === "tempo");

    return (
        <SectionCard title="Development services" description="Local workers and observability containers.">
            {servicesQuery.isLoading || workersQuery.isLoading ? (
                <div className="grid gap-3 md:grid-cols-2">
                    <Skeleton className="h-32" />
                    <Skeleton className="h-32" />
                </div>
            ) : servicesQuery.isError || workersQuery.isError ? (
                <div role="alert" className="rounded-lg border border-destructive p-3 text-sm">
                    Development service controls are unavailable. Confirm this is an explicitly enabled local
                    development session.
                </div>
            ) : (
                <div className="grid min-w-0 gap-3 md:grid-cols-2">
                    <section className="rounded-lg border border-border p-4">
                        <div className="mb-3 flex items-center gap-2">
                            <Activity aria-hidden="true" className="size-4" />
                            <h3 className="font-semibold">Celery workers</h3>
                        </div>
                        <div className="flex flex-col gap-2">
                            {workersQuery.data?.workers.map((worker) => (
                                <div key={worker.profile} className="flex flex-wrap items-center justify-between gap-2">
                                    <div>
                                        <div className="text-sm font-medium">{worker.profile}</div>
                                        <div className="text-xs text-muted-foreground">
                                            {worker.status} · {worker.queue_depth} queued
                                        </div>
                                    </div>
                                    <div className="flex gap-2">
                                        <Button
                                            size="sm"
                                            variant="secondary"
                                            disabled={workerMutation.isPending || worker.status === "healthy"}
                                            onClick={() =>
                                                workerMutation.mutate({ profile: worker.profile, action: "start" })
                                            }
                                        >
                                            <Play aria-hidden="true" /> Start
                                        </Button>
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            disabled={workerMutation.isPending || worker.status === "stopped"}
                                            onClick={() =>
                                                workerMutation.mutate({ profile: worker.profile, action: "stop" })
                                            }
                                        >
                                            <Square aria-hidden="true" /> Stop
                                        </Button>
                                    </div>
                                </div>
                            ))}
                        </div>
                    </section>
                    <section className="rounded-lg border border-border p-4">
                        <h3 className="mb-3 font-semibold">Monitoring</h3>
                        <div className="flex flex-col gap-2 text-sm">
                            <div>
                                Prometheus:{" "}
                                <span className="text-muted-foreground">{prometheus?.status ?? "stopped"}</span>
                            </div>
                            <div>
                                Tempo: <span className="text-muted-foreground">{tempo?.status ?? "stopped"}</span>
                            </div>
                            <div>
                                Grafana: <span className="text-muted-foreground">{grafana?.status ?? "stopped"}</span>
                            </div>
                        </div>
                        <div className="mt-4 flex flex-wrap gap-2">
                            <Button
                                size="sm"
                                disabled={monitoringBusy}
                                onClick={() => serviceMutation.mutate({ service: "all", action: "start" })}
                            >
                                <Play aria-hidden="true" /> Start Monitoring
                            </Button>
                            <Button
                                size="sm"
                                variant="outline"
                                disabled={monitoringBusy}
                                onClick={() => serviceMutation.mutate({ service: "all", action: "stop" })}
                            >
                                <Square aria-hidden="true" /> Stop Monitoring
                            </Button>
                            <Button
                                size="sm"
                                variant="secondary"
                                disabled={grafana?.status !== "healthy"}
                                onClick={() => openExternalUrl(GRAFANA_URL)}
                            >
                                <ExternalLink aria-hidden="true" /> Open Grafana
                            </Button>
                        </div>
                    </section>
                </div>
            )}
        </SectionCard>
    );
}
