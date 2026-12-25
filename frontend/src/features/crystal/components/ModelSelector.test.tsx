import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { ModelSelector } from "./ModelSelector";

describe("ModelSelector", () => {
    it.each([
        {
            status: 403,
            title: "Permission denied",
            description: "You do not have permission to access this Crystal workspace or inspection.",
        },
        {
            status: 401,
            title: "Sign-in required",
            description: "Your session is no longer authorized. Sign in again to continue.",
        },
    ])("presents $status model loading errors without exposing the raw response", ({ status, title, description }) => {
        render(
            <ModelSelector
                versions={[]}
                value=""
                onChange={vi.fn()}
                error={new ApiError({ status, detail: "Raw upstream error", fieldErrors: {} })}
            />,
        );

        const alert = screen.getByRole("alert");
        expect(alert).toHaveTextContent(title);
        expect(alert).toHaveTextContent(description);
        expect(alert).not.toHaveTextContent("Raw upstream error");
    });
});
