import { AlertTriangle, ChevronDown } from "lucide-react";

import { formatMoney } from "@/lib/api/clients";
import { SERVICES } from "@/lib/api/service-requests";
import { routeOf } from "@/lib/flights";
import { cn } from "@/lib/utils";

import {
  COMPONENT_LABEL,
  PEOPLE,
  figures,
  inCurrency,
  moneyMinus,
  negativeRevenue,
  packageParts,
  zeroPeople,
  zeroRevenue,
  type Fx,
  type PersonFigures,
  type TicketValues,
} from "./model";

function naira(value: number | null) {
  return value === null ? "—" : formatMoney(value, "NGN");
}

/**
 * The request as it stands, beside every step. The money leads: the selling
 * price in large type, then cost and revenue, then (on credit) what it does
 * to the client's balance. The title and the details sit around it.
 */
export function SummaryRail({ values }: { values: TicketValues }) {
  const f = figures(values);
  const name = values.payment_type === "credit" ? values.client?.name ?? "" : values.client_name.trim();
  const people = PEOPLE[values.service];
  const passengers = people ? values[people.field].map((p) => p.trim()).filter(Boolean) : [];
  const label = { ticket: "TICKET", visa: "VISA", hotel: "HOTEL", other_service: "SERVICE", travel_package: "TRAVEL PACKAGE" }[
    values.service
  ];
  const passenger = passengers.length ? `${passengers[0]}${passengers.length > 1 ? ` +${passengers.length - 1}` : ""}` : "";
  const party = [name, passenger].filter(Boolean).join("_");
  // The title's amount is always in Naira.
  const amount = f.sellingNaira !== null ? `₦${f.sellingNaira.toLocaleString("en-NG", { maximumFractionDigits: 2 })}` : "…";
  const margin = f.revenue !== null && f.selling ? (f.revenue / f.selling) * 100 : null;
  const revenueTone = f.revenue === null ? "none" : negativeRevenue(f) ? "bad" : zeroRevenue(f) ? "zero" : "good";
  const money = (value: number | null) => inCurrency(value, f.pricingFx);

  const rows: Array<[string, string]> = [
    ["Payment", values.payment_type === "credit" ? "Credit" : values.payment_type === "cash" ? "Cash" : "—"],
    [values.party_type === "affiliate" ? "Affiliate" : "Client", name || "—"],
    ["Service", SERVICES[values.service].label],
    ...(people ? ([[people.many, passengers.length ? String(passengers.length) : "—"]] as Array<[string, string]>) : []),
    ...(values.service === "ticket" ? ([["Route", routeOf(values) || "—"]] as Array<[string, string]>) : []),
    ...(values.service === "visa" ? ([["Visa", values.country.trim() || "—"]] as Array<[string, string]>) : []),
    ...(values.service === "hotel" ? ([["Hotel", values.hotel_name.trim() || "—"]] as Array<[string, string]>) : []),
    ...(values.service === "other_service" ? ([["Service type", values.service_type.trim() || "—"]] as Array<[string, string]>) : []),
    ...(values.service === "travel_package"
      ? ([
          ["Package", values.package_name.trim() || "—"],
          ["Components", values.components.length ? String(values.components.length) : "—"],
        ] as Array<[string, string]>)
      : []),
  ];

  return (
    <aside
      aria-label="Request summary"
      className="overflow-hidden rounded-xl border border-border bg-card shadow-[0_1px_3px_rgba(9,9,11,0.06),0_12px_32px_-16px_rgba(13,71,161,0.35)] lg:sticky lg:top-4"
    >
      {/* The title, as it will read everywhere */}
      <div className="bg-[#0d47a1] px-5 py-4 text-white">
        <p className="text-xs text-white/75">This request will read</p>
        <p className="mt-1 break-words text-sm font-semibold leading-5 [overflow-wrap:anywhere]">
          [{label}] Client: [{party || "…"} | Amount: {amount}]
        </p>
      </div>

      {/* The money */}
      <div className="px-5 pt-5 pb-4">
        <p className="text-xs font-medium text-muted-foreground">
          {values.service === "travel_package" ? "Total selling price" : "Selling price"}
        </p>
        <p className="mt-1 text-[1.75rem] font-bold leading-none tracking-tight tabular-nums text-foreground">{money(f.selling)}</p>
        {f.pricingFx ? (
          <p className="mt-1.5 text-xs tabular-nums text-muted-foreground">
            {naira(f.sellingNaira)} at ₦{f.pricingFx.rate?.toLocaleString("en-NG", { maximumFractionDigits: 6 }) ?? "—"}
          </p>
        ) : null}
        <dl className="mt-4 grid grid-cols-2 gap-2.5">
          <div className="rounded-lg bg-muted/60 px-3 py-2.5">
            <dt className="text-xs text-muted-foreground">Cost price</dt>
            <dd className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">{money(f.cost)}</dd>
          </div>
          <div
            className={cn(
              "rounded-lg px-3 py-2.5",
              revenueTone === "good" && "bg-[#16a34a]/10 dark:bg-[#16a34a]/15",
              revenueTone === "bad" && "bg-[#dc2626]/10 dark:bg-[#dc2626]/15",
              revenueTone === "zero" && "bg-amber-500/10",
              revenueTone === "none" && "bg-muted/60",
            )}
          >
            <dt className="text-xs text-muted-foreground">Revenue</dt>
            <dd
              className={cn(
                "mt-0.5 text-sm font-semibold tabular-nums",
                revenueTone === "good" && "text-success-text",
                revenueTone === "bad" && "text-destructive-text",
                revenueTone === "zero" && "text-amber-800 dark:text-amber-200",
                revenueTone === "none" && "text-foreground",
              )}
            >
              {money(f.revenue)}
            </dd>
            {f.pricingFx ? <dd className="text-[11px] tabular-nums text-muted-foreground">{naira(f.revenueNaira)}</dd> : null}
            {margin !== null ? (
              <dd className="text-[11px] tabular-nums text-muted-foreground">{margin.toFixed(1)}% margin</dd>
            ) : null}
          </div>
        </dl>
        {values.service === "travel_package" && values.components.length ? (
          <Breakdown
            pricingFx={f.pricingFx}
            items={(() => {
              const counts: Record<string, number> = {};
              const parts = packageParts(values, f.pricingFx);
              return values.components.map((component, index) => {
                counts[component.kind] = (counts[component.kind] ?? 0) + 1;
                return {
                  key: component.key,
                  label: `${COMPONENT_LABEL[component.kind]} ${counts[component.kind]}`,
                  selling: parts[index].selling,
                  cost: parts[index].cost,
                  people: parts[index].people.length > 1 ? parts[index].people : [],
                };
              });
            })()}
          />
        ) : f.people.length > 1 ? (
          <Breakdown
            pricingFx={f.pricingFx}
            items={f.people.map((person) => ({ key: String(person.index), label: person.name, selling: person.selling, cost: person.cost, people: [] }))}
          />
        ) : null}
        {revenueTone === "bad" ? (
          <p className="mt-2 text-xs text-destructive-text">
            {f.people.length > 1 ? "A selling price is below its cost price." : "The selling price is below the cost price."}
          </p>
        ) : revenueTone === "zero" ? (
          <p className="mt-2 text-xs text-amber-800 dark:text-amber-200">
            {f.people.length > 1 ? `No profit on ${zeroPeople(f).join(", ")}` : "No profit"}: you will be asked to confirm.
          </p>
        ) : null}
      </div>

      {/* What it does to the client's credit */}
      {f.credit && values.client ? (
        <div className={cn("border-t px-5 py-4", f.needsApproval ? "border-amber-500/40 bg-amber-500/[0.07]" : "border-border")}>
          <p className="text-xs font-medium text-muted-foreground">Credit · {values.client.currency}</p>
          <dl className="mt-2 space-y-1.5 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">Available</dt>
              <dd className="tabular-nums">{formatMoney(f.available ?? 0, values.client.currency)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">This request</dt>
              <dd className="tabular-nums">{f.requested === null ? "—" : `− ${formatMoney(f.requested, values.client.currency)}`}</dd>
            </div>
            <div className="flex items-baseline justify-between gap-3 border-t border-border pt-2">
              <dt className="font-semibold text-foreground">Balance after</dt>
              <dd className={cn("text-base font-bold tabular-nums", f.needsApproval ? "text-destructive-text" : "text-foreground")}>
                {f.balanceAfter === null ? "—" : formatMoney(f.balanceAfter, values.client.currency)}
              </dd>
            </div>
          </dl>
          {f.needsApproval ? (
            <p className="mt-2 flex gap-1.5 text-xs text-amber-800 dark:text-amber-200">
              <AlertTriangle className="mt-px size-3.5 shrink-0" aria-hidden="true" />
              Over the credit limit: this will need approval.
            </p>
          ) : null}
        </div>
      ) : null}

      {/* Everything else, compact */}
      <dl className="space-y-1.5 border-t border-border bg-muted/20 px-5 py-4 text-[13px]">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-3">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0 truncate text-right text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
    </aside>
  );
}

type BreakdownItem = {
  key: string;
  label: string;
  selling: number | null;
  cost: number | null;
  /** A package component's people, when it has several. */
  people: PersonFigures[];
};

const revenueClass = (revenue: number | null) =>
  revenue === null
    ? "text-muted-foreground"
    : revenue < 0
      ? "text-destructive-text"
      : revenue === 0
        ? "text-amber-800 dark:text-amber-200"
        : "text-success-text";

/** The prices per person (or a package's per component, then per person), folded away until asked for. */
function Breakdown({ items, pricingFx }: { items: BreakdownItem[]; pricingFx: Fx }) {
  const money = (value: number | null) => inCurrency(value, pricingFx);
  const minus = (selling: number | null, cost: number | null) => (selling !== null && cost !== null ? moneyMinus(selling, cost) : null);
  return (
    <details className="group mt-3 rounded-lg border border-border">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 rounded-lg px-3 py-2 text-xs font-medium text-foreground outline-none hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
        <span>
          View breakdown <span className="font-normal text-muted-foreground">({items.length})</span>
        </span>
        <ChevronDown className="size-4 text-muted-foreground transition-transform duration-200 group-open:rotate-180" aria-hidden="true" />
      </summary>
      <ol className="divide-y divide-border border-t border-border">
        {items.map((item) => {
          const revenue = minus(item.selling, item.cost);
          return (
            <li key={item.key} className="px-3 py-2.5">
              <div className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 truncate text-xs font-semibold text-foreground">{item.label}</span>
                <span
                  className={cn("whitespace-nowrap text-xs font-semibold tabular-nums", revenueClass(revenue))}
                  aria-label={`Revenue ${money(revenue)}`}
                >
                  {money(revenue)}
                </span>
              </div>
              <p className="mt-0.5 text-[11px] tabular-nums text-muted-foreground">
                <span className="whitespace-nowrap">Selling {money(item.selling)}</span>
                {" · "}
                <span className="whitespace-nowrap">Cost {money(item.cost)}</span>
              </p>
              {item.people.length ? (
                <ul className="mt-1.5 space-y-1 border-l border-border pl-2.5">
                  {item.people.map((person) => (
                    <li key={person.index} className="flex items-baseline justify-between gap-3 text-[11px]">
                      <span className="min-w-0 truncate text-muted-foreground">{person.name}</span>
                      <span className="whitespace-nowrap tabular-nums text-muted-foreground">
                        {money(person.selling)} · <span className={revenueClass(person.revenue)}>{money(person.revenue)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          );
        })}
      </ol>
    </details>
  );
}
