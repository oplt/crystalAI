import { apiFetchStream } from "./api";

/** Fetch a binary response through the same authenticated transport as JSON APIs. */
export async function apiFetchBlob(path: string, options: RequestInit = {}, retry = true): Promise<Blob> {
    const response = await apiFetchStream(path, options, retry);
    return response.blob();
}
