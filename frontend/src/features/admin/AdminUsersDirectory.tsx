import { useState } from "react";
import type { AdminUser } from "@/features/admin/adminApi";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { NativeSelect } from "../../components/ui/native-select";
import { Switch } from "../../components/ui/switch";
import { formatDate } from "@/lib/formatters";

type AdminUsersDirectoryProps = {
    users: AdminUser[];
    isMobile: boolean;
    isUpdating: boolean;
    currentUserId?: string;
    onStatusChange: (userId: string, isActive: boolean) => void;
    onPermissionsChange: (
        userId: string,
        permissions: Pick<AdminUser, "is_admin" | "crystal_role">,
    ) => void;
};

function selectedCrystalRole(value: string): AdminUser["crystal_role"] {
    if (value === "owner" || value === "editor" || value === "viewer") {
        return value;
    }
    return null;
}

const CRYSTAL_ROLE_OPTIONS = [
    { value: "owner", label: "Owner" },
    { value: "editor", label: "Editor" },
    { value: "viewer", label: "Viewer" },
] as const;

function isAdminSwitchDisabled(user: AdminUser, currentUserId: string | undefined, disabled: boolean) {
    return (
        disabled ||
        (currentUserId === user.id && user.is_admin) ||
        (!user.is_active && !user.is_admin)
    );
}

function isPermissionSaveDisabled(
    user: AdminUser,
    disabled: boolean,
    isDirty: boolean,
    isAdmin: boolean,
    crystalRole: string,
) {
    return disabled || !isDirty || (!user.is_active && (isAdmin || crystalRole !== ""));
}

function UserStatusSwitch({
    user,
    disabled,
    onChange,
}: {
    user: AdminUser;
    disabled: boolean;
    onChange: (isActive: boolean) => void;
}) {
    const action = user.is_active ? "Deactivate" : "Activate";
    return (
        <Switch
            checked={user.is_active}
            disabled={disabled}
            onCheckedChange={onChange}
            aria-label={`${action} ${user.full_name ?? user.email}`}
        />
    );
}

function UserBadges({ user }: { user: AdminUser }) {
    return (
        <div className="flex flex-wrap gap-2">
            {user.roles.map((role) => (
                <Badge key={role} variant="outline">
                    {role}
                </Badge>
            ))}
            {user.crystal_role && <Badge variant="secondary">Crystal {user.crystal_role}</Badge>}
            <Badge variant={user.is_verified ? "success" : "secondary"}>
                {user.is_verified ? "Verified" : "Unverified"}
            </Badge>
        </div>
    );
}

function UserPermissionsEditor({
    user,
    currentUserId,
    disabled,
    onSave,
}: {
    user: AdminUser;
    currentUserId?: string;
    disabled: boolean;
    onSave: (permissions: Pick<AdminUser, "is_admin" | "crystal_role">) => void;
}) {
    const [isAdmin, setIsAdmin] = useState(user.is_admin);
    const [crystalRole, setCrystalRole] = useState(user.crystal_role ?? "");
    const isDirty = isAdmin !== user.is_admin || crystalRole !== (user.crystal_role ?? "");

    return (
        <div className="flex min-w-56 flex-col gap-2">
            <label className="flex items-center justify-between gap-3 text-sm">
                <span>Administrator</span>
                <Switch
                    checked={isAdmin}
                    disabled={isAdminSwitchDisabled(user, currentUserId, disabled)}
                    onCheckedChange={setIsAdmin}
                    aria-label={`Grant administrator access for ${user.full_name ?? user.email}`}
                />
            </label>
            <label className="flex flex-col gap-1 text-sm">
                <span>Crystal workspace role</span>
                <NativeSelect
                    className="h-(--control-height-compact)"
                    value={crystalRole}
                    disabled={disabled}
                    onChange={(event) => setCrystalRole(event.target.value)}
                    aria-label={`Crystal workspace role for ${user.full_name ?? user.email}`}
                >
                    <option value="">No Crystal access</option>
                    {CRYSTAL_ROLE_OPTIONS.map((role) => (
                        <option
                            key={role.value}
                            value={role.value}
                            disabled={!user.is_active && user.crystal_role !== role.value}
                        >
                            {role.label}
                        </option>
                    ))}
                </NativeSelect>
            </label>
            <Button
                size="sm"
                variant="outline"
                aria-label={`Save permissions for ${user.full_name ?? user.email}`}
                disabled={isPermissionSaveDisabled(user, disabled, isDirty, isAdmin, crystalRole)}
                onClick={() =>
                    onSave({
                        is_admin: isAdmin,
                        crystal_role: selectedCrystalRole(crystalRole),
                    })
                }
            >
                Save permissions
            </Button>
            {!user.is_active && (isAdmin || crystalRole !== "") && (
                <span className="text-xs text-muted-foreground">Activate the account before granting access.</span>
            )}
        </div>
    );
}

function MobileUserCard({
    user,
    disabled,
    isUpdating,
    currentUserId,
    onStatusChange,
    onPermissionsChange,
}: {
    user: AdminUser;
    disabled: boolean;
    isUpdating: boolean;
    currentUserId?: string;
    onStatusChange: (isActive: boolean) => void;
    onPermissionsChange: (
        permissions: Pick<AdminUser, "is_admin" | "crystal_role">,
    ) => void;
}) {
    return (
        <article className="rounded-xl border border-border p-4">
            <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <p className="break-words font-medium">{user.full_name ?? "Unnamed user"}</p>
                    <p className="break-all text-muted-foreground">{user.email}</p>
                </div>
                <UserStatusSwitch user={user} disabled={disabled} onChange={onStatusChange} />
            </div>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                <UserBadges user={user} />
                <span className="text-sm/5 text-muted-foreground">Joined {formatDate(user.created_at)}</span>
            </div>
            <div className="mt-4 border-t border-border pt-4">
                <UserPermissionsEditor
                    key={`${user.id}-${user.is_admin}-${user.crystal_role ?? "none"}`}
                    user={user}
                    currentUserId={currentUserId}
                    disabled={isUpdating}
                    onSave={onPermissionsChange}
                />
            </div>
        </article>
    );
}

function UserTable({
    users,
    isUpdating,
    currentUserId,
    onStatusChange,
    onPermissionsChange,
}: Omit<AdminUsersDirectoryProps, "isMobile">) {
    return (
        <div className="overflow-auto">
            <table className="w-full text-sm/5">
                <thead>
                    <tr className="border-b border-border">
                        <th scope="col" className="p-2 text-left">
                            Email
                        </th>
                        <th scope="col" className="p-2 text-left">
                            Name
                        </th>
                        <th scope="col" className="p-2 text-left">
                            Roles
                        </th>
                        <th scope="col" className="p-2 text-left">
                            Permissions
                        </th>
                        <th scope="col" className="p-2 text-left">
                            Verified
                        </th>
                        <th scope="col" className="p-2 text-left">
                            Joined
                        </th>
                        <th scope="col" className="p-2 text-center">
                            Active
                        </th>
                    </tr>
                </thead>
                <tbody>
                    {users.map((user) => (
                        <tr key={user.id} className="border-b border-border">
                            <td className="break-all p-2">{user.email}</td>
                            <td className="break-words p-2">{user.full_name ?? "—"}</td>
                            <td className="p-2">
                                <UserBadges user={user} />
                            </td>
                            <td className="p-2">
                                <UserPermissionsEditor
                                    key={`${user.id}-${user.is_admin}-${user.crystal_role ?? "none"}`}
                                    user={user}
                                    currentUserId={currentUserId}
                                    disabled={isUpdating}
                                    onSave={(permissions) => onPermissionsChange(user.id, permissions)}
                                />
                            </td>
                            <td className="p-2">{user.is_verified ? "Verified" : "Unverified"}</td>
                            <td className="p-2">{formatDate(user.created_at)}</td>
                            <td className="p-2 text-center">
                                <UserStatusSwitch
                                    user={user}
                                    disabled={isUpdating || currentUserId === user.id}
                                    onChange={(isActive) => onStatusChange(user.id, isActive)}
                                />
                            </td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

export function AdminUsersDirectory(props: AdminUsersDirectoryProps) {
    if (props.isMobile) {
        return (
            <div className="grid gap-3">
                {props.users.map((user) => (
                    <MobileUserCard
                        key={user.id}
                        user={user}
                        disabled={props.isUpdating || props.currentUserId === user.id}
                        isUpdating={props.isUpdating}
                        currentUserId={props.currentUserId}
                        onStatusChange={(isActive) => props.onStatusChange(user.id, isActive)}
                        onPermissionsChange={(permissions) => props.onPermissionsChange(user.id, permissions)}
                    />
                ))}
            </div>
        );
    }
    return <UserTable {...props} />;
}
