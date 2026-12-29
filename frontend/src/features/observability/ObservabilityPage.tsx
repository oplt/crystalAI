import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { ExternalLink } from "lucide-react";
import { useTabQueryParam } from "@/lib/searchParams";
import { PageHeader, PageShell, PageTabs, PageToolbar, TabsPanel } from "../../components/PageLayout";
import { InvestigationContextFields } from "./InvestigationContextFields";
import { ObservabilityHealthGrid } from "./ObservabilityHealthGrid";
import { useObservabilityView } from "./useObservabilityView";
import { buildGrafanaUrl, openExternalUrl } from "./urlBuilders";
import { DevelopmentServicesPanel } from "./DevelopmentServicesPanel";

const OBSERVABILITY_TABS = ["context", "health", "development"] as const;

export default function ObservabilityPage({ headerTabs }: { headerTabs?: ReactNode } = {}) {
    const model = useObservabilityView();
    const links = model.linksQuery.data;
    const developmentEnabled = !import.meta.env.PROD && import.meta.env.VITE_DEV_SERVICES_ENABLED === "true";
    const [tab, setTab] = useTabQueryParam(OBSERVABILITY_TABS, "context");

    return (
        <PageShell width="wide">
            {headerTabs}
            <PageHeader
                title="Observability"
                description="Inspect service health, diagnostics, and operational shortcuts."
            />
            <PageToolbar>
                <Button
                    variant="default"
                    disabled={!model.technicalAccess || !links?.dashboards.application_overview.url}
                    onClick={() => {
                        const url = buildGrafanaUrl(links?.dashboards.application_overview.url, model.context);
                        if (url) openExternalUrl(url);
                    }}
                    type="button"
                >
                    <ExternalLink />
                    Open Grafana
                </Button>
            </PageToolbar>
            {model.linksQuery.isError && (
                <div role="alert" className="rounded-lg border border-border p-3 text-sm/5">
                    Observability links are unavailable. Health checks can still render when the status endpoint
                    responds.
                </div>
            )}
            <PageTabs
                value={tab}
                onChange={setTab}
                tabs={[
                    { value: "context", label: "Investigation context" },
                    { value: "health", label: "System health" },
                    ...(developmentEnabled ? [{ value: "development" as const, label: "Development" }] : []),
                ]}
                ariaLabel="Observability panels"
                className="mb-0"
            >
                <TabsPanel value="context">
                    <InvestigationContextFields filters={model.filters} setters={model.setters} />
                </TabsPanel>
                <TabsPanel value="health">
                    <ObservabilityHealthGrid
                        context={model.context}
                        healthItems={model.healthItems}
                        linksQuery={model.linksQuery}
                        statusQuery={model.statusQuery}
                    />
                </TabsPanel>
                {developmentEnabled && (
                    <TabsPanel value="development">
                        <DevelopmentServicesPanel />
                    </TabsPanel>
                )}
            </PageTabs>
        </PageShell>
    );
}
