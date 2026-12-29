import { crystalApi } from "@/api/crystal";
import { ApiError } from "@/lib/api";
import { PreviewFrameDecoder, PreviewFrameError } from "./previewFrames";

export type CameraStreamSnapshot = {
    frame?: Blob;
    error?: unknown;
    isLoading: boolean;
};

const EMPTY_SNAPSHOT: CameraStreamSnapshot = Object.freeze({ isLoading: false });
const INITIAL_RETRY_MS = 2_000;
const MAX_RETRY_MS = 30_000;

export class CameraStreamEntry {
    private listeners = new Set<() => void>();
    private snapshot = EMPTY_SNAPSHOT;
    private sourceKey: string | null = null;
    private references = 0;
    private generation = 0;
    private controller: AbortController | null = null;
    private reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
    private retryTimer: ReturnType<typeof setTimeout> | null = null;
    private retryAttempt = 0;
    private suspended = false;
    private readonly cameraId: string;

    constructor(cameraId: string) {
        this.cameraId = cameraId;
    }

    getSnapshot = (): CameraStreamSnapshot => this.snapshot;

    subscribe = (listener: () => void): (() => void) => {
        this.listeners.add(listener);
        return () => this.listeners.delete(listener);
    };

    acquire(sourceKey: string): () => void {
        const sourceChanged = this.sourceKey !== sourceKey;
        if (sourceChanged) {
            this.stopConnection();
            this.sourceKey = sourceKey;
            this.retryAttempt = 0;
            this.setSnapshot({ isLoading: true });
        }
        this.references += 1;
        if (
            !this.suspended &&
            (sourceChanged || (!this.controller && (!this.snapshot.error || shouldRetry(this.snapshot.error))))
        ) {
            this.connect();
        }

        let released = false;
        return () => {
            if (released) return;
            released = true;
            this.references = Math.max(0, this.references - 1);
            if (this.references === 0) {
                this.stopConnection();
                this.setSnapshot({ ...this.snapshot, isLoading: false });
            }
        };
    }

    retry(): void {
        if (this.references === 0 || this.suspended) return;
        this.retryAttempt = 0;
        this.stopConnection();
        this.setSnapshot({ frame: this.snapshot.frame, isLoading: true });
        this.connect(true);
    }

    setSuspended(suspended: boolean): void {
        if (this.suspended === suspended) return;
        this.suspended = suspended;
        if (suspended) {
            this.stopConnection();
            this.setSnapshot({ ...this.snapshot, isLoading: false });
        } else if (this.references > 0 && (!this.snapshot.error || shouldRetry(this.snapshot.error))) {
            this.setSnapshot({ frame: this.snapshot.frame, isLoading: true });
            this.connect();
        }
    }

    dispose(): void {
        this.stopConnection();
        this.references = 0;
        this.setSnapshot(EMPTY_SNAPSHOT);
    }

    private connect(force = false): void {
        if (this.suspended || this.references === 0 || this.controller || !this.sourceKey) return;
        if (!force && this.snapshot.error && !shouldRetry(this.snapshot.error)) return;
        if (this.retryTimer) clearTimeout(this.retryTimer);
        this.retryTimer = null;
        const controller = new AbortController();
        this.controller = controller;
        const generation = ++this.generation;
        this.setSnapshot({ frame: this.snapshot.frame, isLoading: true });
        void this.consume(controller, generation);
    }

    private async cleanupReader(reader: ReadableStreamDefaultReader<Uint8Array> | null): Promise<void> {
        if (!reader) return;
        await reader.cancel().catch(() => undefined);
        reader.releaseLock();
    }

    private async consume(controller: AbortController, generation: number): Promise<void> {
        let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
        try {
            const response = await crystalApi.streamCameraPreview(this.cameraId, controller.signal);
            if (!response.body) throw new Error("Camera preview stream is unavailable.");
            if (!this.isCurrent(controller, generation)) {
                await response.body.cancel().catch(() => undefined);
                return;
            }
            reader = response.body.getReader();
            this.reader = reader;
            await this.readFrames(reader, controller, generation);
            if (this.isCurrent(controller, generation)) {
                throw new Error("Live preview ended. Reconnecting…");
            }
        } catch (error) {
            if (!this.isCurrent(controller, generation)) return;
            this.controller = null;
            this.setSnapshot({ frame: this.snapshot.frame, error, isLoading: false });
            if (shouldRetry(error)) this.scheduleRetry();
        } finally {
            await this.cleanupReader(reader);
            if (this.isCurrent(controller, generation)) {
                this.controller = null;
                this.reader = null;
                this.scheduleRetry();
            }
        }
    }

    private async readFrames(
        reader: ReadableStreamDefaultReader<Uint8Array>,
        controller: AbortController,
        generation: number,
    ): Promise<void> {
        const decoder = new PreviewFrameDecoder((frame) => {
            if (!this.isCurrent(controller, generation)) return;
            this.retryAttempt = 0;
            this.setSnapshot({ frame, isLoading: false });
        });
        while (this.isCurrent(controller, generation)) {
            const chunk = await reader.read();
            if (chunk.done) {
                decoder.finish();
                return;
            }
            decoder.push(chunk.value);
        }
    }

    private scheduleRetry(): void {
        if (this.suspended || this.references === 0 || this.retryTimer) return;
        const delay = Math.min(INITIAL_RETRY_MS * 2 ** this.retryAttempt, MAX_RETRY_MS);
        this.retryAttempt += 1;
        this.retryTimer = setTimeout(() => {
            this.retryTimer = null;
            this.setSnapshot({ frame: this.snapshot.frame, isLoading: true });
            this.connect();
        }, delay);
    }

    private stopConnection(): void {
        if (this.retryTimer) clearTimeout(this.retryTimer);
        this.retryTimer = null;
        this.generation += 1;
        this.controller?.abort();
        void this.reader?.cancel().catch(() => undefined);
        this.controller = null;
        this.reader = null;
    }

    private isCurrent(controller: AbortController, generation: number): boolean {
        return !controller.signal.aborted && this.controller === controller && this.generation === generation;
    }

    private setSnapshot(snapshot: CameraStreamSnapshot): void {
        this.snapshot = snapshot;
        for (const listener of this.listeners) listener();
    }
}

function shouldRetry(error: unknown): boolean {
    if (error instanceof PreviewFrameError) return false;
    if (!(error instanceof ApiError)) return true;
    return error.status === 429 || (error.status >= 500 && error.status !== 501);
}

export class CameraStreamPool {
    private entries = new Map<string, CameraStreamEntry>();
    private suspended = false;

    connection(cameraId: string): CameraStreamEntry {
        let entry = this.entries.get(cameraId);
        if (!entry) {
            entry = new CameraStreamEntry(cameraId);
            entry.setSuspended(this.suspended);
            this.entries.set(cameraId, entry);
        }
        return entry;
    }

    setSuspended(suspended: boolean): void {
        if (this.suspended === suspended) return;
        this.suspended = suspended;
        for (const entry of this.entries.values()) entry.setSuspended(suspended);
    }

    dispose(): void {
        for (const entry of this.entries.values()) entry.dispose();
        this.suspended = false;
    }
}
