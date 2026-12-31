import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Factory, Plus } from "lucide-react";
import { crystalApi, type CrystalStation } from "@/api/crystal";
import { PageHeader, PageShell, Stack } from "@/components/PageLayout";
import { Button } from "@/components/ui/button";
import { queryKeys } from "@/lib/queryKeys";
import { StationFormDialog } from "../components/StationForm";
import { DeleteStationDialog, StationListSection } from "../components/StationList";
import {
    emptyStationDraft,
    stationDraftFromStation,
    stationSchema,
    type StationFormDraft,
} from "../stationUtils";
import { crystalErrorPresentation } from "../utils";

export default function CrystalStationsPage() {
    const queryClient = useQueryClient();
    const stations = useQuery({
        queryKey: queryKeys.crystal.stations(),
        queryFn: ({ signal }) => crystalApi.listStations(signal),
    });

    const [draft, setDraft] = useState<StationFormDraft>(emptyStationDraft);
    const [editingId, setEditingId] = useState<string | null>(null);
    const [formOpen, setFormOpen] = useState(false);
    const [formError, setFormError] = useState<string | null>(null);
    const [deleteCandidate, setDeleteCandidate] = useState<CrystalStation | null>(null);

    const invalidateStations = () => queryClient.invalidateQueries({ queryKey: queryKeys.crystal.stations() });

    const createMutation = useMutation({
        mutationFn: crystalApi.createStation,
        onSuccess: () => {
            invalidateStations();
            setDraft(emptyStationDraft);
            setFormError(null);
            setFormOpen(false);
        },
        onError: (error) => {
            const presentation = crystalErrorPresentation(error, "Could not create station", "Try again.");
            setFormError(presentation.description);
        },
    });

    const updateMutation = useMutation({
        mutationFn: ({ id, payload }: { id: string; payload: Parameters<typeof crystalApi.updateStation>[1] }) =>
            crystalApi.updateStation(id, payload),
        onSuccess: () => {
            invalidateStations();
            setEditingId(null);
            setDraft(emptyStationDraft);
            setFormError(null);
            setFormOpen(false);
        },
        onError: (error) => {
            const presentation = crystalErrorPresentation(error, "Could not update station", "Try again.");
            setFormError(presentation.description);
        },
    });

    const deleteMutation = useMutation({
        mutationFn: crystalApi.deleteStation,
        onSuccess: () => {
            invalidateStations();
            setDeleteCandidate(null);
        },
    });

    function handleSubmit(event: FormEvent) {
        event.preventDefault();
        setFormError(null);
        const parsed = stationSchema.safeParse(draft);
        if (!parsed.success) {
            setFormError(parsed.error.issues[0]?.message ?? "Check the form.");
            return;
        }
        const { name, location, description, status } = parsed.data;
        if (editingId) {
            updateMutation.mutate({ id: editingId, payload: { name, location, description, status } });
        } else {
            createMutation.mutate({ name, location, description });
        }
    }

    function handleAdd() {
        setEditingId(null);
        setDraft(emptyStationDraft);
        setFormError(null);
        setFormOpen(true);
    }

    function handleEdit(station: CrystalStation) {
        setEditingId(station.id);
        setDraft(stationDraftFromStation(station));
        setFormError(null);
        setFormOpen(true);
    }

    function handleFormOpenChange(open: boolean) {
        setFormOpen(open);
        if (!open) {
            setEditingId(null);
            setDraft(emptyStationDraft);
            setFormError(null);
        }
    }

    const pending = createMutation.isPending || updateMutation.isPending;

    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <PageHeader
                    title="Inspection stations"
                    description="Configure production checkpoints before assigning recipes or cameras."
                    icon={<Factory aria-hidden="true" />}
                    primaryAction={
                        <Button type="button" onClick={handleAdd}>
                            <Plus aria-hidden="true" />
                            Add station
                        </Button>
                    }
                />

                <StationListSection
                    stations={stations.data ?? []}
                    loading={stations.isLoading}
                    error={stations.error}
                    onRetry={() => void stations.refetch()}
                    onEdit={handleEdit}
                    onDelete={setDeleteCandidate}
                />

                <StationFormDialog
                    open={formOpen}
                    onOpenChange={handleFormOpenChange}
                    editing={Boolean(editingId)}
                    draft={draft}
                    onDraftChange={setDraft}
                    onSubmit={handleSubmit}
                    onCancel={() => handleFormOpenChange(false)}
                    pending={pending}
                    error={formError}
                />

                <DeleteStationDialog
                    candidate={deleteCandidate}
                    pending={deleteMutation.isPending}
                    error={deleteMutation.error}
                    onOpenChange={(open) => {
                        if (!open) {
                            setDeleteCandidate(null);
                            deleteMutation.reset();
                        }
                    }}
                    onConfirm={() => deleteCandidate && deleteMutation.mutate(deleteCandidate.id)}
                />
            </Stack>
        </PageShell>
    );
}
