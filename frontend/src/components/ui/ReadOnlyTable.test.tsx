import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ReadOnlyTable } from "./ReadOnlyTable";

describe("ReadOnlyTable", () => {
    it("makes the horizontal scroll region keyboard focusable", () => {
        render(
            <ReadOnlyTable
                ariaLabel="Example data"
                columns={[{ key: "name", label: "Name" }]}
                rows={[{ name: "one" }]}
                renderCell={(row) => row.name}
            />,
        );
        expect(screen.getByRole("table", { name: "Example data" }).parentElement).toHaveAttribute("tabindex", "0");
    });
});
