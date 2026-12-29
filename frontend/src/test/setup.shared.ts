// Shared test setup - safe for both Node and DOM environments
// Stream polyfills for Node.js environments
import { ReadableStream, TransformStream, WritableStream } from "node:stream/web";

for (const [name, value] of Object.entries({
    ReadableStream,
    TransformStream,
    WritableStream,
})) {
    if (typeof (globalThis as Record<string, unknown>)[name] === "undefined") {
        Object.defineProperty(globalThis, name, {
            value,
            configurable: true,
            writable: true,
        });
    }
}
