import { render, screen } from "@testing-library/react";
import { fireEvent } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ImageUploader } from "./ImageUploader";

describe("ImageUploader", () => {
    beforeEach(() => {
        Object.defineProperty(URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:image") });
        Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    });

    it("rejects unsupported files and previews a valid image", async () => {
        const onFileChange = vi.fn();
        const { rerender } = render(<ImageUploader file={null} onFileChange={onFileChange} />);
        const input = screen.getByLabelText("Inspection image file");

        fireEvent.change(input, { target: { files: [new File(["text"], "notes.txt", { type: "text/plain" })] } });
        expect(await screen.findByText(/unsupported file type/)).toBeInTheDocument();

        const validFile = new File(["png"], "evidence.png", { type: "image/png" });
        fireEvent.change(input, { target: { files: [validFile] } });
        expect(onFileChange).toHaveBeenLastCalledWith(expect.objectContaining({ name: "evidence.png" }));
        rerender(<ImageUploader file={validFile} onFileChange={onFileChange} />);
        expect(screen.getByAltText("evidence.png")).toBeInTheDocument();
    });
});
