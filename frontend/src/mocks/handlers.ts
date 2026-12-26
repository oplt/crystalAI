import { http, HttpResponse } from "msw";
import type { AuthUserResponse } from "../lib/generated/types";

const storyUser = {
    id: "story-user",
    email: "stories@example.test",
    full_name: "Story User",
    is_admin: false,
    is_verified: true,
    mfa_enabled: false,
} satisfies AuthUserResponse;

/**
 * Deterministic Storybook-only API fixtures. Keep these aligned with retained
 * application routes; removed project, RAG, and capability APIs are not restored
 * merely to provide stale mocks.
 */
export const handlers = [http.get("*/api/v1/auth/me", () => HttpResponse.json(storyUser))];
