import { apiFetch } from "@/lib/api";
import type {
    AdminUserListResponse as GeneratedAdminUserListResponse,
    AdminUserResponse,
} from "@/lib/generated/types";

export type AdminUser = AdminUserResponse;
export type AdminUserListResponse = GeneratedAdminUserListResponse;
export type AdminUserPermissions = Pick<AdminUser, "is_admin" | "crystal_role">;

export async function listAdminUsers(params?: {
    page?: number;
    page_size?: number;
    search?: string;
    signal?: AbortSignal;
}): Promise<AdminUserListResponse> {
    const qs = new URLSearchParams();
    if (params?.page) qs.set("page", String(params.page));
    if (params?.page_size) qs.set("page_size", String(params.page_size));
    if (params?.search) qs.set("search", params.search);
    return apiFetch<AdminUserListResponse>(`/admin/users?${qs.toString()}`, { signal: params?.signal });
}

export async function updateUserStatus(userId: string, payload: { is_active: boolean }): Promise<AdminUser> {
    return apiFetch<AdminUser>(`/admin/users/${encodeURIComponent(userId)}/status`, {
        method: "PATCH",
        body: JSON.stringify(payload),
    });
}

export async function updateUserPermissions(
    userId: string,
    payload: AdminUserPermissions,
): Promise<AdminUser> {
    return apiFetch<AdminUser>(`/admin/users/${encodeURIComponent(userId)}/permissions`, {
        method: "PATCH",
        body: JSON.stringify(payload),
    });
}
