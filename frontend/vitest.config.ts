import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

const rootDir = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
    plugins: [react()],
    resolve: {
        alias: {
            "@": path.resolve(rootDir, "src"),
        },
    },
    test: {
        globals: true,
        maxWorkers: 4,

        exclude: ["e2e/**", "node_modules/**", "scripts/**/*.test.mjs"],

        coverage: {
            provider: "v8",
            reporter: ["text", "lcov"],
            exclude: ["src/test/**", "src/**/*.stories.*"],
        },

        projects: [
            {
                // Node project - pure TypeScript logic tests
                test: {
                    name: "node",
                    environment: "node",
                    pool: "vmThreads",
                    isolate: true,
                    setupFiles: ["./src/test/setup.node.ts"],
                    include: ["src/**/*.test.ts"],
                },
            },
            {
                // DOM project - React components, hooks, browser APIs
                test: {
                    name: "dom",
                    environment: "jsdom",
                    pool: "vmThreads",
                    isolate: true,
                    setupFiles: ["./src/test/setup.dom.ts"],
                    include: ["src/**/*.test.tsx"],
                },
            },
        ],
    },
});
