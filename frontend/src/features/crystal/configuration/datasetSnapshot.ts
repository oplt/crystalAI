export interface DatasetImageRow {
    id: string;
    filename: string;
    run: string;
    annotations: number | null;
    split: string;
}
export interface DatasetClassRow {
    id: string;
    classId: number;
    name: string;
}

function records(value: unknown): Record<string, unknown>[] {
    if (!Array.isArray(value)) return [];
    return value.filter(
        (item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item),
    );
}

export function snapshotImages(manifest: Record<string, unknown>): DatasetImageRow[] {
    return records(manifest.items).map((item, index) => ({
        id: String(index),
        filename:
            typeof item.filename === "string"
                ? item.filename
                : (String(item.storage_key ?? "Image")
                      .split("/")
                      .pop() ?? "Image"),
        run: typeof item.sequence_key === "string" ? item.sequence_key : "—",
        annotations: Array.isArray(item.annotations) ? item.annotations.length : null,
        split: typeof item.split === "string" ? item.split : "—",
    }));
}

export function snapshotClasses(manifest: Record<string, unknown>): DatasetClassRow[] {
    return records(manifest.classes).flatMap((item) =>
        typeof item.id === "number" && typeof item.name === "string"
            ? [{ id: String(item.id), classId: item.id, name: item.name }]
            : [],
    );
}
