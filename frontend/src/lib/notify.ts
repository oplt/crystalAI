import { toast } from "@/lib/toast";

type Notification = { message: string; severity?: "error" | "warning" | "info" | "success" };

export function notify({ message, severity = "info" }: Notification): void {
    toast[severity](message);
}
