import { useQuery } from "@tanstack/react-query";
import { Cable } from "lucide-react";
import { z } from "zod";
import { crystalApi } from "@/api/crystal";
import { SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, TextField } from "../configuration/OperationForm";
import { resourceSchema } from "../configuration/validation";
import { ResourceBoundary, ResourceList, ResourcePage, UnavailableOperation } from "../configuration/ResourceView";

const webhookSchema = resourceSchema
    .omit({ description: true })
    .extend({
        endpoint: z.url().refine((value) => new URL(value).protocol === "https:", "Webhook endpoints must use HTTPS."),
    })
    .transform((input) => ({ ...input, protocol: "webhook" }));

export default function CrystalIndustrialIntegrationsPage() {
    const integrations = useQuery({
        queryKey: queryKeys.crystal.industrial,
        queryFn: ({ signal }) => crystalApi.listIndustrialIntegrations(undefined, signal),
    });
    return (
        <ResourcePage
            title="Industrial integrations"
            description="Configure HTTPS webhooks. Live PLC connections are not available."
            icon={Cable}
        >
            <UnavailableOperation
                title="PLC operations unavailable"
                label="Connect PLC"
                explanation="OPC UA and MQTT connections, heartbeats and control operations are disabled until phase 0.4 is complete. Configuration validation does not establish a network connection."
            />
            <ResourceBoundary query={integrations}>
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
                            Webhook testing sends an HTTPS probe. Endpoint allowlists and server network policies still
                            apply.
                        </p>
                    </OperationForm>
                </SectionCard>
                <SectionCard title="Configured integrations">
                    <ResourceList
                        items={integrations.data ?? []}
                        render={(item) => (
                            <>
                                <p>
                                    {item.name} — {item.protocol} —{" "}
                                    {item.protocol === "webhook" ? item.status : "Live connection unavailable"}
                                </p>
                                {item.last_error ? <p className="text-sm">{item.last_error}</p> : null}
                                {item.protocol === "webhook" ? (
                                    <OperationForm
                                        schema={z.object({})}
                                        mutationFn={() => crystalApi.testIndustrialIntegration(item.id)}
                                        invalidate={[queryKeys.crystal.industrial]}
                                        label={`Test webhook ${item.name}`}
                                    >
                                        <p className="text-sm text-muted-foreground">
                                            Send a connection test to {item.endpoint}.
                                        </p>
                                    </OperationForm>
                                ) : null}
                            </>
                        )}
                    />
                </SectionCard>
            </ResourceBoundary>
        </ResourcePage>
    );
}
