import { createContext } from "react";
import type { CameraStreamPool } from "./cameraStreamPool";

export const CameraStreamPoolContext = createContext<CameraStreamPool | null>(null);
