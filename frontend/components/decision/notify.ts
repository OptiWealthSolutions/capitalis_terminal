import { isAxiosError } from "axios";
import toast from "react-hot-toast";
import { errMsg } from "@/lib/api";

/** Toasts mutation errors the api interceptor does not already surface (it owns 401/402/429/5xx/network). */
export function notifyError(e: unknown): void {
  if (isAxiosError(e)) {
    const status = e.response?.status;
    if (!e.response || status === undefined || status >= 500 || [401, 402, 429].includes(status)) return;
  }
  toast.error(errMsg(e instanceof Error ? e.message : null));
}
