import { Fragment, useState, type KeyboardEvent } from "react";
import { Box, Trash2, Upload } from "lucide-react";
import type { CrystalModel, CrystalModelDetail } from "@/api/crystal";
import { EmptyState, LoadingState } from "@/components/Feedback";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { modelTaskTypeLabel } from "../modelUtils";
import { crystalErrorPresentation } from "../utils";
import { ModelVersionPanel } from "./ModelVersionPanel";

type ModelTableRowProps = {
    model: CrystalModel;
    detail?: CrystalModelDetail;
    expanded: boolean;
    uploadOpen: boolean;
    onToggle: () => void;
    onUpload: () => void;
    onUploadOpenChange: (open: boolean) => void;
    onChanged: () => Promise<void>;
    onDelete: (model: CrystalModel) => void;
};

function ModelTableRow({
    model,
    detail,
    expanded,
    uploadOpen,
    onToggle,
    onUpload,
    onUploadOpenChange,
    onChanged,
    onDelete,
}: ModelTableRowProps) {
    const expansionId = `model-versions-${model.id}`;
    function handleKeyDown(event: KeyboardEvent<HTMLTableRowElement>) {
        if (event.target !== event.currentTarget) return;
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        onToggle();
    }

    return (
        <Fragment>
            <tr
                className="cursor-pointer border-b border-border last:border-b-0 hover:bg-muted/40"
                tabIndex={0}
                aria-expanded={expanded}
                aria-controls={expanded ? expansionId : undefined}
                onClick={onToggle}
                onKeyDown={handleKeyDown}
            >
                <td className="max-w-0 truncate py-2.5 pr-3 font-medium">
                    <span className="flex min-w-0 items-center gap-1.5">
                        <Box className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                        <span className="truncate">{model.name}</span>
                    </span>
                </td>
                <td className="max-w-0 truncate py-2.5 pr-3">
                    <Badge variant="outline">{modelTaskTypeLabel(model.task_type)}</Badge>
                </td>
                <td
                    className="max-w-0 truncate py-2.5 pr-3 text-muted-foreground"
                    title={model.description ?? undefined}
                >
                    {model.description || "—"}
                </td>
                <td className="py-2 pl-2">
                    <div className="flex shrink-0 items-center justify-end gap-1">
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Upload new version for ${model.name}`}
                            title="Upload new version"
                            onClick={(event) => {
                                event.stopPropagation();
                                onUpload();
                            }}
                            onKeyDown={(event) => event.stopPropagation()}
                        >
                            <Upload aria-hidden="true" />
                        </Button>
                        <Button
                            type="button"
                            variant="ghost"
                            size="icon-sm"
                            aria-label={`Delete ${model.name}`}
                            title="Delete model"
                            onClick={(event) => {
                                event.stopPropagation();
                                onDelete(model);
                            }}
                            onKeyDown={(event) => event.stopPropagation()}
                        >
                            <Trash2 aria-hidden="true" />
                        </Button>
                    </div>
                </td>
            </tr>
            {expanded ? (
                <tr>
                    <td colSpan={4} id={expansionId} className="pb-4">
                        {detail ? (
                            <ModelVersionPanel
                                model={detail}
                                onChanged={onChanged}
                                uploadOpen={uploadOpen}
                                onUploadOpenChange={onUploadOpenChange}
                            />
                        ) : (
                            <LoadingState label={`Loading versions for ${model.name}`} />
                        )}
                    </td>
                </tr>
            ) : null}
        </Fragment>
    );
}

type ModelListSectionProps = {
    models: readonly CrystalModel[];
    details: readonly CrystalModelDetail[];
    loading: boolean;
    error: unknown;
    onRetry: () => void;
    onChanged: () => Promise<void>;
    onDelete: (model: CrystalModel) => void;
};

export function ModelListSection({
    models,
    details,
    loading,
    error,
    onRetry,
    onChanged,
    onDelete,
}: ModelListSectionProps) {
    const [expandedId, setExpandedId] = useState<string | null>(null);
    const [uploadOpen, setUploadOpen] = useState(false);
    const detailsById = new Map(details.map((detail) => [detail.id, detail]));
    function toggleRow(modelId: string) {
        setExpandedId(expandedId === modelId ? null : modelId);
        setUploadOpen(false);
    }
    function openUpload(modelId: string) {
        setExpandedId(modelId);
        setUploadOpen(true);
    }
    const presentation = crystalErrorPresentation(
        error,
        "Model registry unavailable",
        "Could not load models and versions.",
    );
    return (
        <QueryBoundary
            isLoading={loading}
            isError={Boolean(error)}
            error={error}
            errorTitle={presentation.title}
            errorDescription={presentation.description}
            onRetry={onRetry}
            loadingFallback={<LoadingState label="Loading models and versions" />}
        >
            {models.length ? (
                <div className="overflow-x-auto rounded-md border border-border bg-card px-3">
                    <table className="w-full table-fixed text-left text-sm">
                        <thead>
                            <tr className="border-b border-border">
                                <th scope="col" className="w-[24%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Name
                                </th>
                                <th scope="col" className="w-[18%] py-2.5 pr-3 font-medium text-muted-foreground">
                                    Task type
                                </th>
                                <th scope="col" className="py-2.5 pr-3 font-medium text-muted-foreground">
                                    Description
                                </th>
                                <th scope="col" className="w-24 py-2.5 pl-2">
                                    <span className="sr-only">Actions</span>
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {models.map((model) => (
                                <ModelTableRow
                                    key={model.id}
                                    model={model}
                                    detail={detailsById.get(model.id)}
                                    expanded={expandedId === model.id}
                                    uploadOpen={expandedId === model.id && uploadOpen}
                                    onToggle={() => toggleRow(model.id)}
                                    onUpload={() => openUpload(model.id)}
                                    onUploadOpenChange={setUploadOpen}
                                    onChanged={onChanged}
                                    onDelete={onDelete}
                                />
                            ))}
                        </tbody>
                    </table>
                </div>
            ) : (
                <EmptyState
                    icon={<Box aria-hidden="true" />}
                    title="No models configured"
                    description="Add a model entry to upload and approve versions for inspection."
                />
            )}
        </QueryBoundary>
    );
}
