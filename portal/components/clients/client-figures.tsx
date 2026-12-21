"use client";

import { useEffect, useState } from "react";

import { formatWhen } from "@/components/clients/client-history";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchClientSummary, formatMoney, type ClientKind, type ClientSummary } from "@/lib/api/clients";

function Figure({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-base font-semibold tabular-nums text-foreground break-words">{value}</dd>
      {hint ? <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

/**
 * What has been done with a client, all time: its transactions and what they
 * sold for and earned; for credit clients what was charged, repaid and given
 * back by credit notes; for cash clients what was received and is still owed.
 * `reloadKey` loads it again (after a repayment).
 */
export function ClientFigures({ id, kind, reloadKey = 0 }: { id: string; kind: ClientKind; reloadKey?: number }) {
  const [summary, setSummary] = useState<ClientSummary | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchClientSummary(id, kind)
      .then((data) => !cancelled && (setSummary(data), setFailed(false)))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [id, kind, reloadKey]);

  if (failed && !summary) return null; // Secondary: the client itself still shows.

  return (
    <Card className="gap-0 rounded-xl border border-border bg-card p-5 shadow-xs">
      <h2 className="text-sm font-semibold text-foreground">Figures</h2>
      <p className="mt-0.5 text-xs text-muted-foreground">All time. Transactions are those that went through.</p>
      {!summary ? (
        <div className="mt-4 grid gap-4 sm:grid-cols-4">
          {Array.from({ length: 4 }).map((_, index) => (
            <Skeleton key={index} className="h-12" />
          ))}
        </div>
      ) : (
        <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-4">
          <Figure label="Transactions" value={summary.transactions.toLocaleString("en-GB")} />
          <Figure label="Sold for" value={formatMoney(summary.sold)} />
          <Figure label="Revenue" value={formatMoney(summary.revenue)} />
          <Figure
            label="Last transaction"
            value={summary.last_transaction_at ? formatWhen(summary.last_transaction_at) : "None yet"}
          />
          {kind === "credit" ? (
            <>
              <Figure label="Charged to credit" value={formatMoney(summary.charged, summary.currency)} />
              <Figure
                label="Repaid"
                value={formatMoney(summary.repaid, summary.currency)}
                hint={`${summary.repayments ?? 0} repayment${summary.repayments === 1 ? "" : "s"}`}
              />
              <Figure label="Credit notes" value={formatMoney(summary.credit_notes, summary.currency)} />
            </>
          ) : (
            <>
              <Figure label="Received" value={formatMoney(summary.received)} />
              <Figure
                label="Still owed"
                value={formatMoney(summary.owed)}
                hint={`${summary.unpaid_transactions ?? 0} unpaid transaction${summary.unpaid_transactions === 1 ? "" : "s"}`}
              />
            </>
          )}
          <Figure label="Waiting for approval" value={summary.pending_approval.toLocaleString("en-GB")} />
          <Figure label="Cancelled, voided or rejected" value={summary.cancelled_or_voided.toLocaleString("en-GB")} />
        </dl>
      )}
    </Card>
  );
}
