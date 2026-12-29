const MAX_PREVIEW_BYTES = 2 * 1024 * 1024;

export class PreviewFrameError extends Error {
    constructor(message: string) {
        super(message);
        this.name = "PreviewFrameError";
    }
}

/** Decode bounded, length-prefixed JPEGs without buffering the whole stream. */
export class PreviewFrameDecoder {
    private header = new Uint8Array(4);
    private headerOffset = 0;
    private frame: Uint8Array<ArrayBuffer> | null = null;
    private frameOffset = 0;
    private onFrame: (frame: Blob) => void;

    constructor(onFrame: (frame: Blob) => void) {
        this.onFrame = onFrame;
    }

    push(chunk: Uint8Array): void {
        let offset = 0;
        while (offset < chunk.length) {
            const target = this.frame ?? this.header;
            const written = this.frame ? this.frameOffset : this.headerOffset;
            const count = Math.min(target.length - written, chunk.length - offset);
            target.set(chunk.subarray(offset, offset + count), written);
            offset += count;
            if (this.frame) {
                this.frameOffset += count;
                if (this.frameOffset === this.frame.length) this.finishFrame();
            } else {
                this.headerOffset += count;
                if (this.headerOffset === 4) this.startFrame();
            }
        }
    }

    finish(): void {
        if (this.headerOffset || this.frame) throw new PreviewFrameError("Camera preview ended during a frame.");
    }

    private startFrame(): void {
        const length = new DataView(this.header.buffer).getUint32(0);
        if (length < 5 || length > MAX_PREVIEW_BYTES) throw new PreviewFrameError("Invalid camera preview frame size.");
        this.frame = new Uint8Array(length);
        this.frameOffset = 0;
        this.headerOffset = 0;
    }

    private finishFrame(): void {
        const frame = this.frame;
        if (!frame) return;
        const end = frame.length;
        if (
            frame[0] !== 255 ||
            frame[1] !== 216 ||
            frame[2] !== 255 ||
            frame[end - 2] !== 255 ||
            frame[end - 1] !== 217
        ) {
            throw new PreviewFrameError("Camera preview returned an invalid JPEG.");
        }
        this.onFrame(new Blob([frame], { type: "image/jpeg" }));
        this.frame = null;
        this.frameOffset = 0;
    }
}
