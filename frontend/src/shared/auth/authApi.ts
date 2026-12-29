import { apiFetch, type ApiRequestOptions } from "@/lib/api";
import type { AuthSessionResponse, AuthUserResponse, MfaEnableResponse } from "@/lib/generated/types";

export type AuthUser = AuthUserResponse;
export type AuthResponse = AuthSessionResponse;
export type MfaSetup = MfaEnableResponse;

export async function me(options?: ApiRequestOptions) {
    return apiFetch<AuthUser>("/auth/me", options);
}

export async function logout() {
    return apiFetch("/auth/logout", {
        method: "POST",
    });
}
