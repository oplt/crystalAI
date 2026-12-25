import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Cable } from "lucide-react";
import { crystalApi } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { Field, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { ProjectScope } from "../components/ProjectScope";
import { useCrystalProjects } from "../hooks/useCrystalProjects";

export default function CrystalIndustrialIntegrationsPage() {
    const { projects, projectId, selectedProjectId, setSelectedProjectId } = useCrystalProjects();
    const queryClient = useQueryClient();
    const [name, setName] = useState("");
    const [protocol, setProtocol] = useState<"opcua" | "mqtt" | "webhook">("opcua");
    const [endpoint, setEndpoint] = useState("");
    const [stationId, setStationId] = useState("");
    const [nodeMappings, setNodeMappings] = useState("{}");
    const [timeoutMs, setTimeoutMs] = useState("30000");
    const [credential, setCredential] = useState("");
    const integrations = useQuery({
        queryKey: ["crystal", "industrial-integrations", projectId],
        queryFn: ({ signal }) => crystalApi.listIndustrialIntegrations(projectId || undefined, signal),
        enabled: Boolean(projectId),
    });
    const stations = useQuery({
        queryKey: ["crystal", "stations", projectId],
        queryFn: ({ signal }) => crystalApi.listStations(projectId || undefined, signal),
        enabled: Boolean(projectId),
    });
    const create = useMutation({
        mutationFn: () => {
            let mappings: Record<string, string>;
            try {
                mappings = JSON.parse(nodeMappings) as Record<string, string>;
            } catch {
                throw new Error("Node mappings must be valid JSON.");
            }
            return crystalApi.createIndustrialIntegration({
                project_id: projectId,
                station_id: stationId || null,
                name,
                protocol,
                endpoint,
                node_mappings: mappings,
                handshake: { ready: true, busy: true, result: true, acknowledgement: true },
                timeout_settings: { timeout_ms: Number(timeoutMs) },
                credentials: credential ? { secret: credential } : {},
            });
        },
        onSuccess: async () => {
            setName("");
            setEndpoint("");
            setCredential("");
            await queryClient.invalidateQueries({ queryKey: ["crystal", "industrial-integrations", projectId] });
        },
    });
    function submit(event: FormEvent) {
        event.preventDefault();
        if (projectId && name.trim() && endpoint.trim()) create.mutate();
    }
    return (
        <PageShell width="wide">
            <PageHeader title="Industrial integrations" description="Configure OPC UA, MQTT or webhook equipment adapters without direct machine control." icon={<Cable aria-hidden="true" />} />
            <CrystalWorkspaceNav />
            <Stack gap="lg">
                <ProjectScope projects={projects} projectId={selectedProjectId} onProjectChange={setSelectedProjectId} />
                {projectId ? (
                    <SectionCard title="Connection configuration" description="Credentials are encrypted and never returned by this interface.">
                        <form className="grid gap-4 md:grid-cols-2" onSubmit={submit}>
                            <Field><FieldLabel htmlFor="industrial-name">Name</FieldLabel><Input id="industrial-name" value={name} onChange={(e) => setName(e.target.value)} required /></Field>
                            <Field><FieldLabel htmlFor="industrial-protocol">Protocol</FieldLabel><NativeSelect id="industrial-protocol" value={protocol} onChange={(e) => setProtocol(e.target.value as "opcua" | "mqtt" | "webhook")}><option value="opcua">OPC UA</option><option value="mqtt">MQTT</option><option value="webhook">Webhook</option></NativeSelect></Field>
                            <Field><FieldLabel htmlFor="industrial-endpoint">Endpoint</FieldLabel><Input id="industrial-endpoint" value={endpoint} onChange={(e) => setEndpoint(e.target.value)} placeholder={protocol === "opcua" ? "opc.tcp://plc.local:4840" : protocol === "mqtt" ? "mqtts://broker.local:8883" : "https://mes.example.test/crystal"} required /></Field>
                            <Field><FieldLabel htmlFor="industrial-station">Station</FieldLabel><NativeSelect id="industrial-station" value={stationId} onChange={(e) => setStationId(e.target.value)}><option value="">No station</option>{stations.data?.map((station) => <option key={station.id} value={station.id}>{station.name}</option>)}</NativeSelect></Field>
                            <Field><FieldLabel htmlFor="industrial-mappings">Node mappings / topics (JSON)</FieldLabel><Textarea id="industrial-mappings" value={nodeMappings} onChange={(e) => setNodeMappings(e.target.value)} /></Field>
                            <Field><FieldLabel htmlFor="industrial-secret">Credential secret</FieldLabel><Input id="industrial-secret" type="password" value={credential} onChange={(e) => setCredential(e.target.value)} autoComplete="off" /></Field>
                            <Field><FieldLabel htmlFor="industrial-timeout">Timeout (milliseconds)</FieldLabel><Input id="industrial-timeout" type="number" min="1" max="300000" value={timeoutMs} onChange={(e) => setTimeoutMs(e.target.value)} /></Field>
                            <Button type="submit" disabled={!name.trim() || !endpoint.trim() || create.isPending}>Create integration</Button>
                        </form>
                        {create.error ? <p role="alert" className="mt-3 text-sm text-destructive-deep">{create.error instanceof Error ? create.error.message : "Could not create integration."}</p> : null}
                    </SectionCard>
                ) : null}
                <QueryBoundary isLoading={integrations.isLoading} isError={integrations.isError} error={integrations.error} loadingFallback={<LoadingState label="Loading industrial integrations" />} errorTitle="Industrial integrations unavailable" onRetry={() => void integrations.refetch()}>
                    {integrations.data?.length ? (
                        <SectionCard title="Configured equipment">
                            <div className="grid gap-3 md:grid-cols-2">{integrations.data.map((integration) => (
                                <SectionCard key={integration.id} compact title={integration.name} titleAs="h3" action={<span className="text-xs uppercase">{integration.status}</span>}>
                                    <p className="text-sm text-muted-foreground">{integration.protocol.toUpperCase()} · {integration.endpoint}</p>
                                    {integration.last_error ? <p className="mt-2 text-sm text-destructive-deep">{integration.last_error}</p> : null}
                                    <div className="mt-3 flex flex-wrap gap-2">
                                        <Button type="button" size="sm" variant="outline" onClick={() => crystalApi.testIndustrialIntegration(integration.id).then(() => void integrations.refetch())}>Test connection</Button>
                                        <Button type="button" size="sm" variant="outline" onClick={() => crystalApi.heartbeatIndustrialIntegration(integration.id).then(() => void integrations.refetch())}>Heartbeat</Button>
                                    </div>
                                </SectionCard>
                            ))}</div>
                        </SectionCard>
                    ) : projectId ? <EmptyState icon={<Cable aria-hidden="true" />} title="No industrial integrations" description="Configure an OPC UA, MQTT or webhook connection." /> : null}
                </QueryBoundary>
            </Stack>
        </PageShell>
    );
}
