import { useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from "@/components/ui/dialog";
import { Inline } from "@/components/PageLayout";

export function DatasetStatus({ status }: { status: string }) {
    const labels: Record<string, string> = {
        published: "Published",
        draft: "Draft",
        validating: "Validating",
        validated: "Validated",
        rejected: "Rejected",
    };
    const variant = status === "published" ? "success" : status === "rejected" ? "destructive" : "outline";
    return <Badge variant={variant}>{labels[status] ?? status}</Badge>;
}

export function DatasetActionDialog({
    title,
    description,
    variant = "default",
    children,
}: {
    title: string;
    description: string;
    variant?: "default" | "outline";
    children: (close: () => void) => ReactNode;
}) {
    const [open, setOpen] = useState(false);
    return (
        <Dialog open={open} onOpenChange={setOpen}>
            <DialogTrigger render={<Button variant={variant} />}>{title}</DialogTrigger>
            <DialogContent className="max-w-xl">
                <DialogHeader>
                    <DialogTitle>{title}</DialogTitle>
                    <DialogDescription>{description}</DialogDescription>
                </DialogHeader>
                {children(() => setOpen(false))}
            </DialogContent>
        </Dialog>
    );
}

export function DatasetRecords<T>({
    items,
    children,
}: {
    items: readonly T[];
    children: (visible: readonly T[]) => ReactNode;
}) {
    const [requestedPage, setPage] = useState(0);
    const pageSize = 10;
    const pages = Math.ceil(items.length / pageSize);
    const page = Math.min(requestedPage, Math.max(0, pages - 1));
    return (
        <div className="space-y-4">
            {children(items.slice(page * pageSize, (page + 1) * pageSize))}
            <Inline justify="between">
                <p className="text-sm text-muted-foreground" role="status">
                    {items.length} {items.length === 1 ? "result" : "results"}
                </p>
                {pages > 1 ? (
                    <Inline>
                        <Button variant="outline" disabled={page === 0} onClick={() => setPage(page - 1)}>
                            Previous page
                        </Button>
                        <span className="text-sm">
                            Page {page + 1} of {pages}
                        </span>
                        <Button variant="outline" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
                            Next page
                        </Button>
                    </Inline>
                ) : null}
            </Inline>
        </div>
    );
}
