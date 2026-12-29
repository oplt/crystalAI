import { useQuery } from "@tanstack/react-query";
import { Factory } from "lucide-react";
import { z } from "zod";
import { crystalApi } from "@/api/crystal";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, ResourceFields, TextField } from "../configuration/OperationForm";
import { resourceSchema } from "../configuration/validation";
import { ResourceBoundary, ResourceList, ResourcePage } from "../configuration/ResourceView";

export default function CrystalStationsPage() {
    const stations = useQuery({
        queryKey: queryKeys.crystal.stations(),
        queryFn: ({ signal }) => crystalApi.listStations(signal),
    });
    return (
        <ResourcePage
            title="Inspection stations"
            description="Configure production checkpoints before assigning recipes or cameras."
            icon={Factory}
        >
            <ResourceBoundary query={stations}>
                <ResponsiveCardGrid columns={2}>
                    <SectionCard title="Create station">
                        <OperationForm
                            schema={resourceSchema.extend({ location: z.string().trim().max(255) })}
                            mutationFn={crystalApi.createStation}
                            invalidate={[queryKeys.crystal.stations()]}
                            label="Create station"
                        >
                            <ResourceFields />
                            <TextField name="location" label="Location" maxLength={255} />
                        </OperationForm>
                    </SectionCard>
                    <SectionCard title="Configured stations">
                        <ResourceList
                            items={stations.data ?? []}
                            render={(station) => (
                                <>
                                    <p>
                                        {station.name} — {station.status}
                                    </p>
                                    <p className="text-sm text-muted-foreground">{station.location}</p>
                                    <OperationForm
                                        schema={z.object({ status: z.enum(["active", "inactive", "maintenance"]) })}
                                        mutationFn={(input) => crystalApi.updateStation(station.id, input)}
                                        invalidate={[queryKeys.crystal.stations()]}
                                        label={`Update ${station.name}`}
                                    >
                                        <RecordSelect
                                            name="status"
                                            label={`Status for ${station.name}`}
                                            defaultValue={station.status}
                                            options={[
                                                { id: "active", name: "Active" },
                                                { id: "inactive", name: "Inactive" },
                                                { id: "maintenance", name: "Maintenance" },
                                            ]}
                                        />
                                    </OperationForm>
                                </>
                            )}
                        />
                    </SectionCard>
                </ResponsiveCardGrid>
            </ResourceBoundary>
        </ResourcePage>
    );
}
