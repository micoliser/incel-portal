import { CircleCheck, CircleX, Clock } from "lucide-react";

import type { PaymentCheck } from "@/lib/api/service-requests";

/** Whether Tourism Accounts confirmed that a payment arrived, under its amount. */
export function PaymentCheckLine({ check, when }: { check: PaymentCheck; when: (iso: string) => string }) {
  if (check.status === "confirmed") {
    return (
      <p className="mt-1 flex items-start gap-1.5 text-xs text-success-text">
        <CircleCheck className="mt-px size-3.5 shrink-0" aria-hidden="true" />
        <span>
          Confirmed{check.by ? ` by ${check.by.full_name}` : ""}
          {check.at ? `, ${when(check.at)}` : ""}
        </span>
      </p>
    );
  }
  if (check.status === "not_received") {
    return (
      <p className="mt-1 flex items-start gap-1.5 text-xs text-destructive-text">
        <CircleX className="mt-px size-3.5 shrink-0" aria-hidden="true" />
        <span className="min-w-0 break-words">
          Not received, so it does not count{check.by ? ` (${check.by.full_name}${check.at ? `, ${when(check.at)}` : ""})` : ""}: {check.reason}
        </span>
      </p>
    );
  }
  return (
    <p className="mt-1 flex items-start gap-1.5 text-xs text-muted-foreground">
      <Clock className="mt-px size-3.5 shrink-0" aria-hidden="true" />
      <span>Not confirmed by Tourism Accounts yet</span>
    </p>
  );
}
