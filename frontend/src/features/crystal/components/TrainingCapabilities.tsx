import type { CrystalModule } from "@/api/crystal";
import { Inline } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { trainingProviderLabel, trainingTaskLabel } from "./trainingUtils";

export function TrainingCapabilities({ module }: { module: CrystalModule }) {
    return (
        <SectionCard title="Training providers">
            <div className="space-y-4">
                <Inline gap="md">
                    {Object.entries(module.providers ?? {}).map(([name, capability]) => (
                        <Inline key={name}>
                            <span className="text-sm font-medium">{trainingProviderLabel(name)}</span>
                            <Badge variant={capability.enabled && capability.ready ? "success" : "outline"}>
                                {capability.enabled && capability.ready ? "Ready" : "Unavailable"}
                            </Badge>
                        </Inline>
                    ))}
                </Inline>
                <p className="text-sm text-muted-foreground">
                    Local training runs on a configured worker. External training provides a package to run in your own
                    environment.
                </p>
                <details className="text-sm">
                    <summary className="cursor-pointer font-medium">Provider details</summary>
                    <div className="space-y-3 pt-3">
                        {module.reason ? <p className="text-muted-foreground">{module.reason}</p> : null}
                        <Badge variant="outline">
                            {module.eligible_for_production ? "Production eligible" : "Not production eligible"}
                        </Badge>
                        {Object.entries(module.providers ?? {}).map(([name, capability]) => (
                            <div key={name} className="space-y-1">
                                <p className="font-medium">{trainingProviderLabel(name)}</p>
                                <p className="text-muted-foreground">{capability.reason}</p>
                                <p className="text-muted-foreground">
                                    Supported tasks:{" "}
                                    {capability.supported_tasks
                                        .map((task) =>
                                            trainingTaskLabel(task === "object_detection" ? "detection" : task),
                                        )
                                        .join(", ")}
                                </p>
                            </div>
                        ))}
                    </div>
                </details>
            </div>
        </SectionCard>
    );
}
