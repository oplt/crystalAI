import { useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { CornerDownLeft, Search, X, type LucideIcon } from "lucide-react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";

type Page = {
    label: string;
    path: string;
    icon: LucideIcon;
};

type PageSearchProps = {
    pages: Page[];
};

function isSearchShortcut(event: KeyboardEvent): boolean {
    if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey) {
        return false;
    }

    if (
        event.target instanceof Element &&
        event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable=false]), [role=textbox]")
    ) {
        return false;
    }

    if (event.ctrlKey || event.metaKey) return event.key.toLowerCase() === "k";
    return event.key === "/";
}

export function PageSearch({ pages }: PageSearchProps) {
    const { t } = useTranslation();
    const navigate = useNavigate();
    const location = useLocation();
    const inputRef = useRef<HTMLInputElement>(null);
    const listboxId = useId();
    const [query, setQuery] = useState("");
    const [isOpen, setIsOpen] = useState(false);
    const [highlightedPath, setHighlightedPath] = useState<string>();

    const normalizedQuery = query.trim().toLocaleLowerCase();
    const results = normalizedQuery
        ? pages.filter((page) => page.label.toLocaleLowerCase().includes(normalizedQuery))
        : [];
    const activePath = results.some((page) => page.path === highlightedPath) ? highlightedPath : results[0]?.path;
    const isExpanded = isOpen && results.length > 0;
    const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

    useEffect(() => {
        function handleShortcut(event: KeyboardEvent) {
            if (!isSearchShortcut(event)) return;
            event.preventDefault();
            inputRef.current?.focus();
            inputRef.current?.select();
        }

        window.addEventListener("keydown", handleShortcut);
        return () => window.removeEventListener("keydown", handleShortcut);
    }, []);

    function clearSearch() {
        setQuery("");
        setIsOpen(false);
        setHighlightedPath(undefined);
    }

    function selectPage(path: string) {
        clearSearch();
        inputRef.current?.blur();
        if (path !== location.pathname) navigate(path);
    }

    function moveHighlight(direction: 1 | -1) {
        if (!results.length) return;
        const currentIndex = Math.max(
            0,
            results.findIndex((page) => page.path === activePath),
        );
        const nextIndex = (currentIndex + direction + results.length) % results.length;
        setHighlightedPath(results[nextIndex].path);
    }

    function handleKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
        if (event.nativeEvent.isComposing) return;
        if (event.key === "Escape") {
            event.preventDefault();
            clearSearch();
            inputRef.current?.blur();
            return;
        }
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            moveHighlight(event.key === "ArrowDown" ? 1 : -1);
            return;
        }
        if (event.key === "Enter" && activePath) {
            event.preventDefault();
            selectPage(activePath);
        }
    }

    return (
        <div role="search" className="relative w-full min-w-0 max-w-[360px] sm:w-[240px] lg:w-[300px] xl:w-[360px]">
            <div className="relative">
                <Search
                    className="pointer-events-none absolute left-3 top-1/2 size-4 shrink-0 -translate-y-1/2 text-muted-foreground"
                    aria-hidden="true"
                />
                <input
                    ref={inputRef}
                    type="text"
                    role="combobox"
                    aria-autocomplete="list"
                    aria-label={t("navigation.searchPages")}
                    aria-expanded={isExpanded}
                    aria-controls={isExpanded ? listboxId : undefined}
                    aria-activedescendant={isExpanded && activePath ? `${listboxId}-${activePath}` : undefined}
                    autoComplete="off"
                    spellCheck={false}
                    placeholder={t("actions.search")}
                    value={query}
                    onChange={(event) => {
                        const value = event.target.value;
                        setQuery(value);
                        setIsOpen(value.trim().length > 0);
                        setHighlightedPath(undefined);
                    }}
                    onFocus={() => {
                        if (query.trim()) setIsOpen(true);
                    }}
                    onKeyDown={handleKeyDown}
                    className={`h-(--control-height) w-full min-w-0 rounded-sm border border-input bg-card pl-9 text-base/6 outline-none placeholder:text-muted-foreground focus-visible:border-primary focus-visible:ring-2 focus-visible:ring-ring md:text-sm/5 ${query ? "pr-12" : "pr-3 xl:pr-20"}`}
                />
                {query ? (
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon-sm"
                        aria-label="Clear search"
                        onMouseDown={(event) => event.preventDefault()}
                        onClick={() => {
                            clearSearch();
                            inputRef.current?.focus();
                        }}
                        className="absolute right-0 top-1/2 -translate-y-1/2 text-muted-foreground"
                    >
                        <X className="size-4" aria-hidden="true" />
                    </Button>
                ) : (
                    <kbd
                        aria-hidden="true"
                        className="pointer-events-none absolute right-3 top-1/2 hidden -translate-y-1/2 select-none rounded border border-border bg-muted px-1.5 py-0.5 font-mono text-xs/4 text-muted-foreground xl:inline-block"
                    >
                        {isMac ? "⌘K" : "Ctrl+K"}
                    </kbd>
                )}
            </div>
            {isOpen && query.trim().length > 0 ? (
                <div className="absolute left-0 right-0 top-full z-(--z-popover) mt-1 rounded-md border border-border bg-popover p-1 text-popover-foreground shadow-overlay">
                    {results.length > 0 ? (
                        <>
                            <ul
                                id={listboxId}
                                role={"listbox"}
                                aria-label={t("navigation.searchPages")}
                                className="m-0 flex max-h-72 list-none flex-col gap-0.5 overflow-auto p-0"
                            >
                                {results.map((page) => {
                                    const Icon = page.icon;
                                    const isActive = page.path === activePath;
                                    return (
                                        <li
                                            key={page.path}
                                            id={`${listboxId}-${page.path}`}
                                            role="option"
                                            aria-selected={isActive}
                                            onMouseDown={(event) => event.preventDefault()}
                                            onMouseEnter={() => setHighlightedPath(page.path)}
                                            onClick={() => selectPage(page.path)}
                                            className={`flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm ${isActive ? "bg-muted" : ""}`}
                                        >
                                            <Icon
                                                className="size-4 shrink-0 text-muted-foreground"
                                                aria-hidden="true"
                                            />
                                            <span className="min-w-0 flex-1 truncate">{page.label}</span>
                                            {isActive ? (
                                                <CornerDownLeft
                                                    className="size-3.5 shrink-0 text-muted-foreground"
                                                    aria-hidden="true"
                                                />
                                            ) : null}
                                        </li>
                                    );
                                })}
                            </ul>
                            <div
                                aria-hidden="true"
                                className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border px-2 py-1.5 text-xs/4 text-muted-foreground"
                            >
                                <span>↑ ↓ Navigate</span>
                                <span>↵ Select</span>
                                <span>Esc Close</span>
                            </div>
                        </>
                    ) : (
                        <p role="status" className="px-2 py-1.5 text-sm text-muted-foreground">
                            {t("navigation.noMatchingPages")}
                        </p>
                    )}
                </div>
            ) : null}
        </div>
    );
}
