import { useState, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import type { LucideIcon } from "lucide-react";
import { PageHeader, PageShell, Stack, ActionBar } from "@/components/PageLayout";
import { SectionCard } from "@/components/Section";
import { Button } from "@/components/ui/button";
import { QueryBoundary } from "@/components/ui/QueryBoundary";
import { CrystalWorkspaceNav } from "../components/CrystalWorkspaceNav";
import { crystalErrorPresentation } from "../utils";

export function ResourcePage({
    title,
    description,
    icon: Icon,
    children,
}: {
    title: string;
    description: string;
    icon: LucideIcon;
    children: ReactNode;
}) {
    return (
        <PageShell width="wide">
            <Stack gap="lg">
                <CrystalWorkspaceNav />
                <PageHeader title={title} description={description} icon={<Icon aria-hidden="true" />} />
                {children}
            </Stack>
        </PageShell>
    );
}

export function ResourceBoundary<T>({ query, children }: { query: UseQueryResult<T>; children: ReactNode }) {
    const error = crystalErrorPresentation(query.error, "Records unavailable", "Unable to load records.");
    return (
        <QueryBoundary
            isLoading={query.isLoading}
            isError={query.isError}
            error={query.error}
            errorTitle={error.title}
            errorDescription={error.description}
            onRetry={() => void query.refetch()}
        >
            {children}
        </QueryBoundary>
    );
}

export function ResourceList<T extends { id: string }>({
    items,
    render,
    empty = "No records yet.",
}: {
    items: T[];
    render: (item: T) => ReactNode;
    empty?: string;
}) {
    const [requestedPage, setPage] = useState(0);
    const pageSize = 10;
    const page = Math.min(requestedPage, Math.max(0, Math.ceil(items.length / pageSize) - 1));
    if (!items.length) return <p className="text-sm text-muted-foreground">{empty}</p>;
    return (
        <Stack gap="md">
            <ul className="space-y-3">
                {items.slice(page * pageSize, (page + 1) * pageSize).map((item) => (
                    <li key={item.id} className="space-y-2 border-b border-border pb-3">
                        {render(item)}
                    </li>
                ))}
            </ul>
            <ActionBar align="end">
                <Button variant="outline" disabled={page === 0} onClick={() => setPage(page - 1)}>
                    Previous page
                </Button>
                <span role="status">
                    Page {page + 1} of {Math.ceil(items.length / pageSize)}
                </span>
                <Button
                    variant="outline"
                    disabled={(page + 1) * pageSize >= items.length}
                    onClick={() => setPage(page + 1)}
                >
                    Next page
                </Button>
            </ActionBar>
        </Stack>
    );
}

export function UnavailableOperation({
    title,
    explanation,
    label,
}: {
    title: string;
    explanation: string;
    label: string;
}) {
    return (
        <SectionCard title={title}>
            <p className="text-sm text-muted-foreground">{explanation}</p>
            <Button disabled>{label}</Button>
        </SectionCard>
    );
}
