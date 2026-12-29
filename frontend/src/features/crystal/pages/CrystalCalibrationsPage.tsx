import { useQuery } from "@tanstack/react-query";
import { Ruler } from "lucide-react";
import { z } from "zod";
import { crystalApi, type CrystalCalibration } from "@/api/crystal";
import { ResponsiveCardGrid, SectionCard } from "@/components/Section";
import { Badge } from "@/components/ui/badge";
import { FormGrid } from "@/components/ui/FormGrid";
import { queryKeys } from "@/lib/queryKeys";
import { OperationForm, RecordSelect, TextField } from "../configuration/OperationForm";
import { ResourceBoundary, ResourceList, ResourcePage } from "../configuration/ResourceView";

const positive = z.coerce.number().positive();
const nonnegative = z.coerce.number().nonnegative();
const createSchema = z
    .object({
        version: z.string().trim().min(1).max(128),
        station_id: z.string().min(1),
        camera_id: z.string().optional(),
        lens_id: z.string().trim().max(128).optional(),
        notes: z.string().trim().max(2000).optional(),
        focal_length_mm: positive,
        pixel_size_mm: positive,
        working_distance_mm: positive,
        principal_x: nonnegative,
        principal_y: nonnegative,
        image_width_px: z.coerce.number().int().positive(),
        image_height_px: z.coerce.number().int().positive(),
        scale_factor: z.coerce.number().min(0).max(1),
        translation_mm: nonnegative,
        angular_deg: nonnegative,
        coverage_probability: z.coerce.number().gt(0).max(1),
    })
    .transform(
        ({
            focal_length_mm,
            pixel_size_mm,
            working_distance_mm,
            principal_x,
            principal_y,
            image_width_px,
            image_height_px,
            scale_factor,
            translation_mm,
            angular_deg,
            coverage_probability,
            camera_id,
            lens_id,
            ...rest
        }) => ({
            ...rest,
            camera_id: camera_id || null,
            lens_id: lens_id || null,
            geometry: {
                focal_length_mm,
                pixel_size_mm,
                working_distance_mm,
                principal_point_px: [principal_x, principal_y],
                image_width_px,
                image_height_px,
            },
            uncertainty: { scale_factor, translation_mm, angular_deg, coverage_probability },
        }),
    );

function CalibrationForm({ stations }: { stations: { id: string; name: string }[] }) {
    return (
        <SectionCard
            descriptionAsTooltip
            title="Register calibration"
            description="Create an immutable version for a station and its camera geometry."
        >
            <OperationForm
                schema={createSchema}
                mutationFn={crystalApi.createCalibration}
                invalidate={[queryKeys.crystal.calibrations]}
                label="Register calibration"
            >
                <FormGrid
                    columns="4"
                    className="@min-[640px]/page-content:grid-cols-4 @min-[960px]/page-content:grid-cols-4 @min-[1200px]/page-content:grid-cols-4"
                >
                    <TextField name="version" label="Version" required maxLength={128} />
                    <RecordSelect name="station_id" label="Station" options={stations} />
                    <TextField name="camera_id" label="Camera ID (optional)" maxLength={36} />
                    <TextField name="lens_id" label="Lens ID (optional)" maxLength={128} />
                    <TextField name="focal_length_mm" label="Focal length (mm)" type="number" step="any" required />
                    <TextField name="pixel_size_mm" label="Pixel size (mm)" type="number" step="any" required />
                    <TextField
                        name="working_distance_mm"
                        label="Working distance (mm)"
                        type="number"
                        step="any"
                        required
                    />
                    <TextField name="principal_x" label="Principal point X (px)" type="number" step="any" required />
                    <TextField name="principal_y" label="Principal point Y (px)" type="number" step="any" required />
                    <TextField name="image_width_px" label="Image width (px)" type="number" required />
                    <TextField name="image_height_px" label="Image height (px)" type="number" required />
                    <TextField name="scale_factor" label="Scale uncertainty (0–1)" type="number" step="any" required />
                    <TextField
                        name="translation_mm"
                        label="Translation uncertainty (mm)"
                        type="number"
                        step="any"
                        required
                    />
                    <TextField
                        name="angular_deg"
                        label="Angular uncertainty (degrees)"
                        type="number"
                        step="any"
                        required
                    />
                    <TextField
                        name="coverage_probability"
                        label="Coverage probability (0–1)"
                        type="number"
                        step="any"
                        required
                    />
                    <TextField name="notes" label="Notes" maxLength={2000} />
                </FormGrid>
            </OperationForm>
        </SectionCard>
    );
}

function CalibrationRow({ item, canWrite }: { item: CrystalCalibration; canWrite: boolean }) {
    return (
        <div className="space-y-2 text-sm">
            <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{item.version}</span>
                <Badge variant={item.status === "approved" ? "success" : "outline"}>{item.status}</Badge>
            </div>
            <p className="break-all text-xs text-muted-foreground">
                Station {item.station_id} · Camera {item.camera_id ?? "unspecified"} · Lens{" "}
                {item.lens_id ?? "unspecified"}
            </p>
            <p className="break-all text-xs text-muted-foreground">Checksum: {item.checksum}</p>
            <p className="text-xs text-muted-foreground">
                Created by {item.created_by_id}; reviewed by {item.approved_by_id ?? "pending"}
            </p>
            {item.notes ? <p>{item.notes}</p> : null}
            {item.approval_notes ? <p>Review: {item.approval_notes}</p> : null}
            <details>
                <summary className="cursor-pointer">Geometry and uncertainty</summary>
                <pre className="mt-2 overflow-x-auto rounded-sm border border-border bg-muted p-2 text-xs">
                    {JSON.stringify({ geometry: item.geometry, uncertainty: item.uncertainty }, null, 2)}
                </pre>
            </details>
            {canWrite && item.status === "uploaded" ? (
                <OperationForm
                    schema={z.object({ status: z.enum(["approved", "rejected"]), notes: z.string().max(2000) })}
                    mutationFn={(input) => crystalApi.reviewCalibration(item.id, input)}
                    invalidate={[queryKeys.crystal.calibrations]}
                    label={`Review calibration ${item.version}`}
                >
                    <RecordSelect
                        name="status"
                        label={`Decision for ${item.version}`}
                        options={[
                            { id: "approved", name: "Approve" },
                            { id: "rejected", name: "Reject" },
                        ]}
                    />
                    <TextField name="notes" label="Review notes" maxLength={2000} />
                </OperationForm>
            ) : null}
        </div>
    );
}

export default function CrystalCalibrationsPage() {
    const overview = useQuery({
        queryKey: queryKeys.crystal.overview(),
        queryFn: ({ signal }) => crystalApi.overview(signal),
    });
    const stations = useQuery({
        queryKey: queryKeys.crystal.stations(),
        queryFn: ({ signal }) => crystalApi.listStations(signal),
        enabled: overview.isSuccess,
    });
    const calibrations = useQuery({
        queryKey: queryKeys.crystal.calibrations,
        queryFn: ({ signal }) => crystalApi.listCalibrations(signal),
        enabled: overview.isSuccess,
    });
    const canWrite = overview.data?.role === "owner" || overview.data?.role === "editor";
    return (
        <ResourcePage
            title="Camera calibrations"
            description="Versioned geometry, uncertainty and approval lineage."
            icon={Ruler}
        >
            <ResourceBoundary query={overview}>
                <ResourceBoundary query={stations}>
                    <ResourceBoundary query={calibrations}>
                        <ResponsiveCardGrid columns={2}>
                            {canWrite ? <CalibrationForm stations={stations.data ?? []} /> : null}
                            <SectionCard title="Calibration versions">
                                <ResourceList
                                    items={calibrations.data ?? []}
                                    render={(item) => <CalibrationRow item={item} canWrite={canWrite} />}
                                />
                            </SectionCard>
                        </ResponsiveCardGrid>
                    </ResourceBoundary>
                </ResourceBoundary>
            </ResourceBoundary>
        </ResourcePage>
    );
}
