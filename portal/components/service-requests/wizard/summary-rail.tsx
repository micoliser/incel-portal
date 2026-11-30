import { formatMoney } from "@/lib/api/clients";
import { cn } from "@/lib/utils";

import { figures, type TicketValues } from "./model";

function naira(value: number | null) {
  return value === null ? "—" : formatMoney(value, "NGN");
}

/** The request as it stands, beside every step: its title, who, what and the money. */
export function SummaryRail({ values }: { values: TicketValues }) {
  const f = figures(values);
  const name = values.payment_type === "credit" ? values.client?.name ?? "" : values.client_name.trim();
  const passengers = values.passengers.map((p) => p.trim()).filter(Boolean);
  const passenger = passengers.length ? `${passengers[0]}${passengers.length > 1 ? ` +${passengers.length - 1}` : ""}` : "";
  const party = [name, passenger].filter(Boolean).join("_");
  const amount = f.selling !== null ? `₦${f.selling.toLocaleString("en-NG", { maximumFractionDigits: 2 })}` : "…";

  const rows: Array<[string, string]> = [
    ["Payment", values.payment_type === "credit" ? "Credit" : values.payment_type === "cash" ? "Cash" : "—"],
    [values.party_type === "affiliate" ? "Affiliate" : "Client", name || "—"],
    ["Passengers", passengers.length ? String(passengers.length) : "—"],
    ["Route", values.route.trim().toUpperCase() || "—"],
  ];

  return (
    <aside aria-label="Request summary" className="rounded-xl border border-border bg-card p-5 shadow-xs lg:sticky lg:top-4">
      <p className="text-xs font-medium text-muted-foreground">This request will read</p>
      <p className="mt-1.5 break-words text-sm font-semibold leading-5 text-foreground [overflow-wrap:anywhere]">
        [TICKET] Client: [{party || "…"} | Amount: {amount}]
      </p>
      <dl className="mt-4 space-y-1.5 border-t border-border pt-4 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-3">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 truncate text-right">{value}</dd>
          </div>
        ))}
      </dl>
      <dl className="mt-4 space-y-1.5 border-t border-border pt-4 text-sm">
        <div className="flex justify-between gap-3">
          <dt className="text-muted-foreground">Selling price</dt>
          <dd className="tabular-nums">{naira(f.selling)}</dd>
        </div>
        <div className="flex justify-between gap-3">
          <dt className="text-muted-foreground">Cost price</dt>
          <dd className="tabular-nums">{naira(f.cost)}</dd>
        </div>
        <div className="flex justify-between gap-3 font-semibold">
          <dt>Revenue</dt>
          <dd className={cn("tabular-nums", f.revenue !== null && f.revenue < 0 && "text-destructive-text")}>{naira(f.revenue)}</dd>
        </div>
      </dl>
      {f.credit && values.client ? (
        <dl className="mt-4 space-y-1.5 border-t border-border pt-4 text-sm">
          <div className="flex justify-between gap-3">
            <dt className="text-muted-foreground">Available</dt>
            <dd className="tabular-nums">{formatMoney(f.available ?? 0, values.client.currency)}</dd>
          </div>
          <div className="flex justify-between gap-3 font-semibold">
            <dt>Balance after</dt>
            <dd className={cn("tabular-nums", f.needsApproval && "text-destructive-text")}>
              {f.balanceAfter === null ? "—" : formatMoney(f.balanceAfter, values.client.currency)}
            </dd>
          </div>
          {f.needsApproval ? (
            <p className="pt-1 text-xs text-amber-800 dark:text-amber-200">Over the credit limit: this will need approval.</p>
          ) : null}
        </dl>
      ) : null}
    </aside>
  );
}
