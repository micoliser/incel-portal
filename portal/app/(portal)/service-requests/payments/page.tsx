"use client";

import { RequestList } from "@/components/service-requests/request-list";

/** Tourism Accounts: cash payments to confirm (2026-12-21). */
export default function PaymentsPage() {
  return (
    <div className="space-y-6 max-w-full">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Payments to confirm</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Reviewed cash transactions with a payment you have not checked yet. Open one to confirm the money arrived, or say it did not.
        </p>
      </div>
      <RequestList
        toConfirm
        empty={{ title: "No payments to confirm", message: "Cash payments appear here once the head of Operations has reviewed them." }}
      />
    </div>
  );
}
