import { useContext, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { CameraStreamPool } from "../cameraStreamPool";
import { CameraStreamPoolContext } from "../cameraStreamPoolContext";

export function useCrystalCameraStream(cameraId: string, enabled: boolean, sourceKey: string) {
    const sharedPool = useContext(CameraStreamPoolContext);
    const [localPool] = useState(() => new CameraStreamPool());
    const pool = useMemo(() => resolvePool(sharedPool, localPool), [sharedPool, localPool]);
    const entry = useMemo(() => resolveEntry(pool, cameraId), [cameraId, pool]);
    const visible = useDocumentVisibility();
    useLocalPoolSuspension(pool, Boolean(sharedPool), visible);

    const active = enabled && visible;
    useAcquireStream(entry, active, sourceKey);

    const snapshot = useEntrySnapshot(entry);
    return makeView(snapshot, active, entry);
}

function useAcquireStream(entry: ReturnType<typeof resolveEntry>, active: boolean, sourceKey: string) {
    useEffect(() => {
        if (!active || !entry) return;
        return entry.acquire(sourceKey);
    }, [active, entry, sourceKey]);
}

function resolvePool(shared: CameraStreamPool | null, local: CameraStreamPool): CameraStreamPool {
    return shared ?? local;
}

function resolveEntry(pool: CameraStreamPool, cameraId: string) {
    return cameraId ? pool.connection(cameraId) : null;
}

function useEntrySnapshot(entry: ReturnType<typeof resolveEntry>) {
    return useSyncExternalStore(
        entry?.subscribe ?? emptySubscribe,
        entry?.getSnapshot ?? getEmptySnapshot,
        getEmptySnapshot,
    );
}

function makeView(
    snapshot: ReturnType<typeof useEntrySnapshot>,
    visible: boolean,
    entry: ReturnType<typeof resolveEntry>,
) {
    const hasSnapshotValue = Boolean(snapshot.frame || snapshot.error);
    return {
        frame: visible ? snapshot.frame : undefined,
        error: visible ? snapshot.error : undefined,
        isLoading: visible && (snapshot.isLoading || !hasSnapshotValue),
        retry: () => entry?.retry(),
    };
}

function useDocumentVisibility(): boolean {
    const [visible, setVisible] = useState(() => document.visibilityState !== "hidden");
    useEffect(() => {
        const onVisibility = () => setVisible(document.visibilityState !== "hidden");
        document.addEventListener("visibilitychange", onVisibility);
        return () => document.removeEventListener("visibilitychange", onVisibility);
    }, []);
    return visible;
}

function useLocalPoolSuspension(pool: CameraStreamPool, shared: boolean, visible: boolean): void {
    useEffect(() => {
        if (shared) return;
        pool.setSuspended(!visible);
    }, [pool, shared, visible]);
}

const EMPTY_SNAPSHOT = Object.freeze({ isLoading: false });
const emptySubscribe = () => () => undefined;
const getEmptySnapshot = () => EMPTY_SNAPSHOT;
