import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { HelpTooltip } from "@/components/ui/HelpTooltip";
import { cardGridClass, type ResponsiveCardColumns } from "./layoutConfig";

export type { ResponsiveCardColumns } from "./layoutConfig";

type ResponsiveCardGridProps = { children: ReactNode; columns?: ResponsiveCardColumns; className?: string };

export function ResponsiveCardGrid({ children, columns = 3, className }: ResponsiveCardGridProps) {
    return (
        <div
            className={cn(
                "grid w-full min-w-0 items-stretch gap-[var(--layout-gap,0.75rem)]",
                cardGridClass[columns],
                className,
            )}
            data-columns={columns}
        >
            {children}
        </div>
    );
}

type SectionCardProps = {
    title?: ReactNode;
    description?: ReactNode;
    descriptionAsTooltip?: boolean;
    action?: ReactNode;
    children: ReactNode;
    variant?: "default" | "subtle" | "outlined" | "flat";
    size?: "default" | "lg";
    compact?: boolean;
    titleAs?: "h2" | "h3" | "h4" | "h5" | "h6";
    className?: string;
    contentClassName?: string;
};

type HeaderProps = Pick<SectionCardProps, "title" | "description" | "descriptionAsTooltip" | "action" | "titleAs">;

function sectionTooltipLabel(title: ReactNode): string {
    return typeof title === "string" && title.trim().length > 0 ? `About ${title}` : "About this section";
}

function sectionCardHeaderClass(descriptionAsTooltip: boolean): string {
    if (descriptionAsTooltip) return "flex shrink-0 flex-row items-start justify-between gap-2";
    return "flex shrink-0 flex-col justify-between gap-2 sm:flex-row sm:items-start";
}

function SectionCardHeading({
    title,
    description,
    showDescription,
    titleAs,
}: Pick<SectionCardProps, "title" | "description" | "titleAs"> & { showDescription: boolean }) {
    if (!title && !showDescription) return null;
    return (
        <div className="min-w-0 flex-1">
            {title ? <CardTitle as={titleAs}>{title}</CardTitle> : null}
            {showDescription ? <CardDescription>{description}</CardDescription> : null}
        </div>
    );
}

function SectionCardActions({
    title,
    description,
    showTooltip,
    action,
}: Pick<SectionCardProps, "title" | "description" | "action"> & { showTooltip: boolean }) {
    if (!showTooltip && !action) return null;
    return (
        <div className="flex shrink-0 items-center gap-1">
            {showTooltip ? (
                <HelpTooltip variant="info" title={description} ariaLabel={sectionTooltipLabel(title)} />
            ) : null}
            {action ? <div className="shrink-0">{action}</div> : null}
        </div>
    );
}

function SectionCardHeader({ title, description, descriptionAsTooltip = false, action, titleAs = "h2" }: HeaderProps) {
    const hasDescription = Boolean(description);
    const showInlineDescription = hasDescription && !descriptionAsTooltip;
    const showTooltip = hasDescription && descriptionAsTooltip;
    if (!title && !showInlineDescription && !showTooltip && !action) return null;
    return (
        <CardHeader className={sectionCardHeaderClass(descriptionAsTooltip)}>
            <SectionCardHeading
                title={title}
                description={description}
                showDescription={showInlineDescription}
                titleAs={titleAs}
            />
            <SectionCardActions title={title} description={description} showTooltip={showTooltip} action={action} />
        </CardHeader>
    );
}

export function SectionCard({
    title,
    description,
    descriptionAsTooltip,
    action,
    children,
    variant = "default",
    size = "default",
    compact = false,
    titleAs,
    className,
    contentClassName,
}: SectionCardProps) {
    return (
        <Card as="section" size={compact ? "sm" : size} variant={variant} className={cn("min-h-0", className)}>
            <SectionCardHeader
                title={title}
                description={description}
                descriptionAsTooltip={descriptionAsTooltip}
                action={action}
                titleAs={titleAs}
            />
            <CardContent className={cn("min-h-0", contentClassName)}>{children}</CardContent>
        </Card>
    );
}
