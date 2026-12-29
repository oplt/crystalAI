// DOM test setup - React + browser APIs
import "./setup.shared";
import "@testing-library/jest-dom";
import "../i18n/config";

if (!globalThis.PointerEvent && typeof globalThis.MouseEvent !== "undefined") {
    globalThis.PointerEvent = globalThis.MouseEvent as unknown as typeof PointerEvent;
}
