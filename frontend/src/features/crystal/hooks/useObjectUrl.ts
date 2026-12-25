import { useEffect, useMemo } from "react";

export function useObjectUrl(blob: Blob | null | undefined): string | undefined {
    const url = useMemo(() => {
        if (!blob || typeof URL.createObjectURL !== "function") return undefined;
        return URL.createObjectURL(blob);
    }, [blob]);

    useEffect(
        () => () => {
            if (url && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(url);
        },
        [url],
    );
    return url;
}
