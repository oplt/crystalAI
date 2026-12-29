import { useQuery } from "@tanstack/react-query";
import { Cable } from "lucide-react";
import { z } from "zod";
import { crystalApi, type CrystalIndustrialIntegration } from "@/api/crystal";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, TextField } from "../configuration/OperationForm";
import { ResourceBoundary, ResourceList, ResourcePage, UnavailableOperation } from "../configuration/ResourceView";
import { resourceSchema } from "../configuration/validation";

const webhookSchema = resourceSchema
    .omit({ description: true })
    .extend({
        endpoint: z.url().refine((value) => new URL(value).protocol === "https:", "Webhook endpoints must use HTTPS."),
    })
    .transform((input) => ({ ...input, protocol: "webhook" }));

function integrationState(item: CrystalIndustrialIntegration): {
    label: string;
    variant: "success" | "warning" | "destructive" | "outline";
    detail: string;
} {
    if (item.protocol !== "webhook") {
        if (item.status === "config_valid" || item.status === "CONFIG_VALID") {
            return {
                label: "CONFIG_VALID",
                variant: "warning",
                detail: "Configuration validated only; no live network session is established.",
            };
        }
        if (item.status === "connected") {
            return {
                label: "Connected",
                variant: "warning",
                detail: "Session reports connected. Application ACK is recorded per delivery below.",
            };
        }
        if (item.status === "degraded") {
            return {
                label: "Report stale",
                variant: "warning",
                detail: "The last connector report is no longer recent; current connectivity is unknown.",
            };
        }
        return {
            label: "Live connection unavailable",
            variant: "outline",
            detail: "Requires the isolated runtime OPC UA/MQTT adapter and target PLC validation.",
        };
    }
    if (item.status === "connected") {
        return { label: "Connected", variant: "success", detail: "Last HTTPS probe succeeded." };
    }
    if (item.status === "error") {
        return { label: "Error", variant: "destructive", detail: item.last_error ?? "Last HTTPS probe failed." };
    }
    return { label: item.status, variant: "outline", detail: "HTTPS webhook configured." };
}

function booleanCapabilityDetail(value: unknown, whenTrue: string, whenFalse: string): string | null {
    return typeof value === "boolean" ? (value ? whenTrue : whenFalse) : null;
}

function stringCapabilityDetail(value: unknown, prefix: string): string | null {
    return typeof value === "string" ? `${prefix}${value}` : null;
}

function observedCapabilityDetail(item: CrystalIndustrialIntegration): string | null {
    const capability = item.capability_json;
    if (!capability) return null;
    const detail = capability.failure_detail ?? capability.detail;
    const details = [
        booleanCapabilityDetail(capability.connected, "connected", "disconnected"),
        booleanCapabilityDetail(capability.heartbeat, "heartbeat observed", "heartbeat not observed"),
        stringCapabilityDetail(capability.reported_by, "reported by "),
        stringCapabilityDetail(capability.error_type, "error type: "),
        stringCapabilityDetail(detail, ""),
    ].filter((value): value is string => value !== null);
    return details.length > 0 ? details.join(" - ") : null;
}

function DeliveryAckStatus({ integrationId }: { integrationId: string }) {
    const deliveries = useQuery({
        queryKey: queryKeys.crystal.industrialDeliveries(integrationId),
        queryFn: ({ signal }) => crystalApi.listIndustrialDeliveries(integrationId, signal),
    });
    if (deliveries.isPending) {
        return (
            <p role="status" className="text-xs text-muted-foreground">
                Checking recent delivery ACKs…
            </p>
        );
    }
    if (deliveries.isError) {
        return (
            <p role="alert" className="text-xs text-destructive">
                Delivery ACK evidence unavailable.
            </p>
        );
    }
    const acknowledged = deliveries.data?.find(
        (delivery) => delivery.status === "acknowledged" && delivery.acknowledged_at !== null,
    );
    if (!acknowledged?.acknowledged_at) {
        return <p className="text-xs text-muted-foreground">No application ACK in the recent delivery window.</p>;
    }
    const timestamp = new Date(acknowledged.acknowledged_at).toLocaleString();
    if (acknowledged.ack_source === "downstream") {
        return (
            <p className="text-xs text-success-deep">
                Downstream ACK observed for delivery {acknowledged.id} at {timestamp}.
            </p>
        );
    }
    if (acknowledged.ack_source === "manual") {
        const actor = acknowledged.acknowledged_by_id ? ` by ${acknowledged.acknowledged_by_id}` : "";
        const reason = acknowledged.ack_reason ? ` Reason: ${acknowledged.ack_reason}` : "";
        return (
            <p className="text-xs text-muted-foreground">
                Manual override ACK recorded for delivery {acknowledged.id} at {timestamp}
                {actor}.{reason}
            </p>
        );
    }
    return (
        <p className="text-xs text-muted-foreground">
            ACK recorded for delivery {acknowledged.id} at {timestamp} (legacy record; source unknown).
        </p>
    );
}

function IntegrationRow({ item, canWrite }: { item: CrystalIndustrialIntegration; canWrite: boolean }) {
    const state = integrationState(item);
    const capabilityDetail = observedCapabilityDetail(item);
    return (
        <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{item.name}</span>
                <Badge variant="outline">{item.protocol}</Badge>
                <Badge variant={state.variant}>{state.label}</Badge>
            </div>
            <p className="text-xs text-muted-foreground">{state.detail}</p>
            {item.protocol !== "webhook" && item.status === "connected" ? (
                <DeliveryAckStatus integrationId={item.id} />
            ) : null}
            {capabilityDetail ? (
                <p className="text-xs text-muted-foreground">Last reported capability: {capabilityDetail}</p>
            ) : null}
            {item.last_error ? <p className="text-sm text-destructive">{item.last_error}</p> : null}
            {item.protocol === "webhook" && canWrite ? (
                <OperationForm
                    schema={z.object({})}
                    mutationFn={() => crystalApi.testIndustrialIntegration(item.id)}
                    invalidate={[queryKeys.crystal.industrial]}
                    label={`Test webhook ${item.name}`}
                >
                    <p className="text-sm text-muted-foreground">Send a connection test to {item.endpoint}.</p>
                </OperationForm>
            ) : null}
        </div>
    );
}

export default function CrystalIndustrialIntegrationsPage() {
    const overview = useQuery({
        queryKey: queryKeys.crystal.overview(),
        queryFn: ({ signal }) => crystalApi.overview(signal),
    });
    const canWrite = overview.data?.role === "owner" || overview.data?.role === "editor";
    const integrations = useQuery({
        queryKey: queryKeys.crystal.industrial,
        queryFn: ({ signal }) => crystalApi.listIndustrialIntegrations(signal),
    });
    return (
        <ResourcePage
            title="Industrial integrations"
            description="Configure HTTPS webhooks and review OPC UA / MQTT handshake readiness states."
            icon={Cable}
        >
            <ResponsiveCardGrid columns={3}>
                <UnavailableOperation
                    title="Direct PLC control disabled"
                    label="Connect PLC"
                    explanation="CONFIG_VALID, connected, and application-acknowledged states are tracked separately. Simulated or advisory feedback is not certified machine safety control."
                />
                <ResourceBoundary query={integrations}>
                    {canWrite ? (
                        <SectionCard title="Create HTTPS webhook">
                            <OperationForm
                                schema={webhookSchema}
                                mutationFn={crystalApi.createIndustrialIntegration}
                                invalidate={[queryKeys.crystal.industrial]}
                                label="Create webhook"
                            >
                                <TextField name="name" label="Name" required maxLength={128} />
                                <TextField name="endpoint" label="HTTPS endpoint" type="url" required />
                                <p className="text-sm text-muted-foreground">
                                    Webhook testing sends an HTTPS probe. Endpoint allowlists and server network
                                    policies still apply.
                                </p>
                            </OperationForm>
                        </SectionCard>
                    ) : null}
                    <SectionCard title="Configured integrations">
                        <ResourceList
                            items={integrations.data ?? []}
                            render={(item) => <IntegrationRow item={item} canWrite={canWrite} />}
                        />
                    </SectionCard>
                </ResourceBoundary>
            </ResponsiveCardGrid>
        </ResourcePage>
    );
}
