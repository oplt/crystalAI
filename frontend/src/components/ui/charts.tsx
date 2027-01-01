import { useId, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { ReadOnlyTable } from "@/components/ui/ReadOnlyTable";
import { Card, CardContent, CardHeader, CardTitle } from "./card";
export { ComparisonCard } from "./ComparisonCard";
export { TrendIndicator } from "./TrendIndicator";
export type ChartDatum = Record<string, string | number | null | undefined>;
// The public string input is retained; only approved semantic color roles are rendered.
export type ChartSeries = { dataKey: string; label?: string; color?: string; stackId?: string };

type ChartFrameProps = {
    title: string;
    description?: string;
    data: ChartDatum[];
    xKey: string;
    series: ChartSeries[];
    height?: number;
    className?: string;
    tableLabel?: string;
};
type LegendEntry = { label: string; color: string };

function ChartTable({
    data,
    xKey,
    series,
    label,
}: {
    data: ChartDatum[];
    xKey: string;
    series: ChartSeries[];
    label: string;
}) {
    const columns = [
        { key: xKey, label: xKey },
        ...series.map((item) => ({ key: item.dataKey, label: item.label ?? item.dataKey })),
    ];
    return (
        <details className="mt-3 rounded-md border border-border p-2 text-xs/4">
            <summary className="cursor-pointer font-medium">View data table</summary>
            <div className="mt-2">
                <ReadOnlyTable
                    ariaLabel={label}
                    columns={columns}
                    rows={data}
                    renderCell={(row, column) => String(row[column.key] ?? "")}
                />
            </div>
        </details>
    );
}

function ChartFrame({
    title,
    description,
    data,
    xKey,
    series,
    height,
    className,
    tableLabel,
    legend,
    children,
}: ChartFrameProps & { children: ReactNode; legend?: LegendEntry[] }) {
    const descriptionId = useId();
    return (
        <Card className={cn(className)}>
            <CardHeader>
                <CardTitle as="h3">{title}</CardTitle>
                {description ? (
                    <p id={descriptionId} className="text-sm text-muted-foreground">
                        {description}
                    </p>
                ) : null}
            </CardHeader>
            <CardContent>
                {data.length > 0 && series.length > 0 ? (
                    <div
                        role="group"
                        aria-label={title}
                        aria-describedby={description ? descriptionId : undefined}
                        className={cn("ui-chart-plot w-full min-w-0", height === undefined && "h-(--chart-height)")}
                        style={height === undefined ? undefined : { height }}
                    >
                        {children}
                    </div>
                ) : (
                    <p
                        className="grid min-h-(--chart-height) place-items-center text-sm text-muted-foreground"
                        role="status"
                    >
                        No chart data available.
                    </p>
                )}
                {legend && legend.length > 0 ? (
                    <ul className="mt-2 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
                        {legend.map((entry) => (
                            <li key={entry.label} className="inline-flex items-center gap-1.5">
                                <span
                                    aria-hidden="true"
                                    className="size-2 rounded-full"
                                    style={{ backgroundColor: entry.color }}
                                />
                                {entry.label}
                            </li>
                        ))}
                    </ul>
                ) : null}
                <ChartTable data={data} xKey={xKey} series={series} label={tableLabel ?? `${title} data`} />
            </CardContent>
        </Card>
    );
}

const defaultColors = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];
const semanticColors = new Set([
    "chart-1",
    "chart-2",
    "chart-3",
    "chart-4",
    "chart-5",
    "success-deep",
    "warning-deep",
    "destructive-deep",
    "information",
    "link-text",
]);
function chartColor(color: string | undefined, index: number) {
    const role = color?.replace(/^var\(--([a-z0-9-]+)\)$/, "$1");
    return role && semanticColors.has(role) ? `var(--${role})` : defaultColors[index % defaultColors.length];
}
const colorAt = (item: ChartSeries, index: number) => chartColor(item.color, index);
const seriesLabel = (item: ChartSeries) => item.label ?? item.dataKey;
const CHART_WIDTH = 640;
const CHART_HEIGHT = 220;
const MARGIN = { top: 12, right: 16, bottom: 30, left: 44 };

function numericValue(value: ChartDatum[string]): number | null {
    if (typeof value === "number") return Number.isFinite(value) ? value : null;
    if (typeof value === "string" && value.trim() !== "") {
        const parsed = Number(value);
        return Number.isFinite(parsed) ? parsed : null;
    }
    return null;
}

function chartRange(data: ChartDatum[], series: ChartSeries[]) {
    const values: number[] = [];
    for (const row of data) {
        for (const item of series) {
            const value = numericValue(row[item.dataKey]);
            if (value !== null) values.push(value);
        }
    }
    const dataMin = values.length ? Math.min(...values) : 0;
    const dataMax = values.length ? Math.max(...values) : 1;
    const min = Math.min(0, dataMin);
    let max = Math.max(0, dataMax);
    if (max === min) max = min + 1;
    return { min, max };
}

function axisTicks(min: number, max: number, count = 4): number[] {
    return Array.from({ length: count + 1 }, (_, index) => min + ((max - min) * index) / count);
}

function formatTick(value: number): string {
    const rounded = Number(value.toFixed(Math.abs(value) < 10 ? 1 : 0));
    return rounded.toLocaleString();
}

function categoryLabels(data: ChartDatum[], xKey: string): string[] {
    return data.map((row) => String(row[xKey] ?? ""));
}

function visibleLabelIndices(count: number): number[] {
    if (count <= 7) return Array.from({ length: count }, (_, index) => index);
    const step = Math.ceil(count / 6);
    return Array.from({ length: count }, (_, index) => index).filter(
        (index) => index % step === 0 || index === count - 1,
    );
}

function ChartAxes({
    data,
    xKey,
    min,
    max,
    plot,
}: {
    data: ChartDatum[];
    xKey: string;
    min: number;
    max: number;
    plot: { left: number; top: number; width: number; height: number };
}) {
    const ticks = axisTicks(min, max);
    const labels = categoryLabels(data, xKey);
    const bottom = plot.top + plot.height;
    const step = labels.length > 1 ? plot.width / (labels.length - 1) : 0;
    return (
        <g>
            {ticks.map((tick) => {
                const y = plot.top + plot.height * (1 - (tick - min) / (max - min));
                return (
                    <g key={tick}>
                        <line
                            x1={plot.left}
                            x2={plot.left + plot.width}
                            y1={y}
                            y2={y}
                            stroke="var(--chart-grid-color)"
                            strokeDasharray="3 3"
                            strokeOpacity={0.65}
                        />
                        <text
                            x={plot.left - 8}
                            y={y + 4}
                            textAnchor="end"
                            fill="var(--chart-axis-color)"
                            className="text-xs"
                        >
                            {formatTick(tick)}
                        </text>
                    </g>
                );
            })}
            {visibleLabelIndices(labels.length).map((index) => (
                <text
                    key={`${index}-${labels[index]}`}
                    x={labels.length > 1 ? plot.left + step * index : plot.left + plot.width / 2}
                    y={bottom + 20}
                    textAnchor="middle"
                    fill="var(--chart-axis-color)"
                    className="text-xs"
                >
                    {labels[index]}
                </text>
            ))}
        </g>
    );
}

function linePoints(
    data: ChartDatum[],
    item: ChartSeries,
    plot: { left: number; top: number; width: number; height: number },
    min: number,
    max: number,
): Array<[number, number]> {
    const step = data.length > 1 ? plot.width / (data.length - 1) : 0;
    const points: Array<[number, number]> = [];
    data.forEach((row, index) => {
        const value = numericValue(row[item.dataKey]);
        if (value === null) return;
        const x = data.length > 1 ? plot.left + step * index : plot.left + plot.width / 2;
        const y = plot.top + plot.height * (1 - (value - min) / (max - min));
        points.push([x, y]);
    });
    return points;
}

function pointsPath(points: Array<[number, number]>): string {
    return points.map(([x, y], index) => `${index === 0 ? "M" : "L"} ${x.toFixed(2)} ${y.toFixed(2)}`).join(" ");
}

function CartesianChart({
    kind,
    data,
    xKey,
    series,
}: {
    kind: "line" | "area" | "bar";
    data: ChartDatum[];
    xKey: string;
    series: ChartSeries[];
}) {
    const plot = {
        left: MARGIN.left,
        top: MARGIN.top,
        width: CHART_WIDTH - MARGIN.left - MARGIN.right,
        height: CHART_HEIGHT - MARGIN.top - MARGIN.bottom,
    };
    const { min, max } = chartRange(data, series);
    return (
        <svg
            viewBox={`0 0 ${CHART_WIDTH} ${CHART_HEIGHT}`}
            preserveAspectRatio="none"
            className="size-full overflow-visible"
            aria-hidden="true"
        >
            <ChartAxes data={data} xKey={xKey} min={min} max={max} plot={plot} />
            {kind === "bar" ? (
                <BarSeries data={data} series={series} plot={plot} min={min} max={max} />
            ) : (
                series.map((item, index) => {
                    const points = linePoints(data, item, plot, min, max);
                    if (!points.length) return null;
                    const stroke = colorAt(item, index);
                    const bottom = plot.top + plot.height;
                    const areaPath =
                        kind === "area"
                            ? `${pointsPath(points)} L ${points[points.length - 1][0].toFixed(2)} ${bottom} L ${points[0][0].toFixed(2)} ${bottom} Z`
                            : null;
                    return (
                        <g key={item.dataKey}>
                            {areaPath ? <path d={areaPath} fill={stroke} fillOpacity={0.2} /> : null}
                            <path
                                d={pointsPath(points)}
                                fill="none"
                                stroke={stroke}
                                strokeWidth={2}
                                vectorEffect="non-scaling-stroke"
                            />
                        </g>
                    );
                })
            )}
        </svg>
    );
}

function BarSeries({
    data,
    series,
    plot,
    min,
    max,
}: {
    data: ChartDatum[];
    series: ChartSeries[];
    plot: { left: number; top: number; width: number; height: number };
    min: number;
    max: number;
}) {
    const groupWidth = plot.width / data.length;
    const hasStacks = series.some((item) => item.stackId);
    const barWidth = hasStacks ? groupWidth * 0.6 : (groupWidth * 0.8) / series.length;
    const offset = hasStacks ? groupWidth * 0.2 : groupWidth * 0.1;
    const zeroY = plot.top + plot.height * (1 - (0 - min) / (max - min));
    return (
        <g>
            {data.map((row, rowIndex) => {
                const stackTotals = new Map<string, number>();
                return series.map((item, seriesIndex) => {
                    const value = numericValue(row[item.dataKey]);
                    if (value === null) return null;
                    const stackKey = item.stackId ?? item.dataKey;
                    const base = item.stackId ? (stackTotals.get(stackKey) ?? 0) : 0;
                    if (item.stackId) stackTotals.set(stackKey, base + value);
                    const start = base;
                    const end = base + value;
                    const yStart = plot.top + plot.height * (1 - (start - min) / (max - min));
                    const yEnd = plot.top + plot.height * (1 - (end - min) / (max - min));
                    const x = plot.left + groupWidth * rowIndex + offset + (hasStacks ? 0 : barWidth * seriesIndex);
                    const y = Math.min(yStart, yEnd);
                    const height = Math.max(1, Math.abs(yEnd - yStart));
                    return (
                        <rect
                            key={`${rowIndex}-${item.dataKey}`}
                            x={x}
                            y={y}
                            width={Math.max(1, barWidth - (hasStacks ? 0 : 2))}
                            height={height}
                            rx={4}
                            fill={colorAt(item, seriesIndex)}
                            data-zero={zeroY}
                        />
                    );
                });
            })}
        </g>
    );
}

function legendFor(series: ChartSeries[]): LegendEntry[] {
    return series.map((item, index) => ({ label: seriesLabel(item), color: colorAt(item, index) }));
}

export function LineChartCard(props: ChartFrameProps) {
    return (
        <ChartFrame {...props} legend={legendFor(props.series)}>
            <CartesianChart kind="line" data={props.data} xKey={props.xKey} series={props.series} />
        </ChartFrame>
    );
}
export function AreaChartCard(props: ChartFrameProps) {
    return (
        <ChartFrame {...props} legend={legendFor(props.series)}>
            <CartesianChart kind="area" data={props.data} xKey={props.xKey} series={props.series} />
        </ChartFrame>
    );
}
export function BarChartCard(props: ChartFrameProps) {
    return (
        <ChartFrame {...props} legend={legendFor(props.series)}>
            <CartesianChart kind="bar" data={props.data} xKey={props.xKey} series={props.series} />
        </ChartFrame>
    );
}
export function DonutChartCard({
    title,
    description,
    data,
    nameKey,
    valueKey,
    colors = defaultColors,
    className,
}: {
    title: string;
    description?: string;
    data: Array<Record<string, string | number>>;
    nameKey: string;
    valueKey: string;
    colors?: string[];
    className?: string;
}) {
    const palette = colors.length ? colors : defaultColors;
    const total = data.reduce((sum, item) => sum + Math.max(0, numericValue(item[valueKey]) ?? 0), 0);
    const radius = 72;
    const innerRadius = 46;
    const center = 110;
    return (
        <ChartFrame
            title={title}
            description={description}
            data={data}
            xKey={nameKey}
            series={[{ dataKey: valueKey, label: valueKey }]}
            className={className}
            legend={data.map((item, index) => ({
                label: String(item[nameKey] ?? ""),
                color: chartColor(palette[index % palette.length], index),
            }))}
        >
            <svg viewBox="0 0 220 220" className="mx-auto size-full" aria-hidden="true">
                {total > 0
                    ? data.map((item, index) => {
                          const value = Math.max(0, numericValue(item[valueKey]) ?? 0);
                          if (value <= 0) return null;
                          const start = data
                              .slice(0, index)
                              .reduce((sum, previous) => sum + Math.max(0, numericValue(previous[valueKey]) ?? 0), 0);
                          const startAngle = (start / total) * Math.PI * 2 - Math.PI / 2;
                          const endAngle = ((start + value) / total) * Math.PI * 2 - Math.PI / 2;
                          const largeArc = endAngle - startAngle > Math.PI ? 1 : 0;
                          const outerStart = [
                              center + radius * Math.cos(startAngle),
                              center + radius * Math.sin(startAngle),
                          ];
                          const outerEnd = [center + radius * Math.cos(endAngle), center + radius * Math.sin(endAngle)];
                          const innerEnd = [
                              center + innerRadius * Math.cos(endAngle),
                              center + innerRadius * Math.sin(endAngle),
                          ];
                          const innerStart = [
                              center + innerRadius * Math.cos(startAngle),
                              center + innerRadius * Math.sin(startAngle),
                          ];
                          const d = [
                              `M ${outerStart[0].toFixed(2)} ${outerStart[1].toFixed(2)}`,
                              `A ${radius} ${radius} 0 ${largeArc} 1 ${outerEnd[0].toFixed(2)} ${outerEnd[1].toFixed(2)}`,
                              `L ${innerEnd[0].toFixed(2)} ${innerEnd[1].toFixed(2)}`,
                              `A ${innerRadius} ${innerRadius} 0 ${largeArc} 0 ${innerStart[0].toFixed(2)} ${innerStart[1].toFixed(2)}`,
                              "Z",
                          ].join(" ");
                          return <path key={index} d={d} fill={chartColor(palette[index % palette.length], index)} />;
                      })
                    : null}
            </svg>
        </ChartFrame>
    );
}
