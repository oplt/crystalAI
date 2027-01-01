export function formatLatency(milliseconds: number | null | undefined): string {
    if (milliseconds == null || !Number.isFinite(milliseconds) || milliseconds < 0) return "—";
    if (milliseconds < 1000) return `${Number(milliseconds.toFixed(1))} ms`;
    return `${(milliseconds / 1000).toFixed(1)} s`;
}
