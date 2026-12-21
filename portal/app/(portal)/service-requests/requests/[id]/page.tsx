"use client";

import { Fragment, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  ArrowLeft,
  ArrowRight,
  BedDouble,
  FileCheck2,
  Plane,
  Sparkles,
  Ban,
  Check,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  ExternalLink,
  FileText,
  ImageIcon,
  Loader2,
  MessageSquare,
  Pencil,
  RotateCcw,
  Send,
  ShieldCheck,
  ShieldX,
  X,
  Undo2,
  Eraser,
  FilePen,
  FileCheck,
  FileX,
  Banknote,
  CircleCheck,
  CircleX,
  HandCoins,
  XCircle,
  Undo,
  Stamp,
} from "lucide-react";
import { toast } from "sonner";

import { personName } from "@/components/clients/staff-picker";
import { AddPaymentDialog } from "@/components/service-requests/add-payment-dialog";
import { CopyReference } from "@/components/service-requests/copy-reference";
import { PaymentCheckLine } from "@/components/service-requests/payment-check";
import { PayoutDialog } from "@/components/service-requests/payout-dialog";
import { CreditMeter } from "@/components/service-requests/wizard/credit-meter";
import { EditBadge, RefundBadge, RequestStatusBadge, ReviewBadge } from "@/components/service-requests/status-badge";
import { PageErrorCard } from "@/components/page-error-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { formatMoney, isNegative } from "@/lib/api/clients";
import {
  addComment,
  approveRequest,
  confirmPayment,
  formatPayBy,
  paymentNotReceived,
  paymentsToCheck,
  payByState,
  cancelRequest,
  declineEdit,
  evidenceLink,
  fetchRequest,
  fetchRequestHistory,
  grantEdit,
  rejectRequest,
  requestChange,
  requestEdit,
  MAX_COMMENT,
  PAYMENT_STATUS_LABELS,
  recommendRefund,
  REFUND_METHOD_LABELS,
  reviewRequest,
  SERVICES,
  sendBackRequest,
  voidRequest,
  type PackageComponent,
  type PersonPrices,
  type RequestEvent,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";
import { hasNextPage } from "@/lib/api/types";
import { extractApiErrorMessage } from "@/lib/api-errors";
import type { Flight } from "@/lib/flights";
import { cn } from "@/lib/utils";

const EVENT_TEXT: Record<RequestEvent["action"], string> = {
  submitted: "submitted the request",
  sent_for_approval: "submitted it; it went for approval",
  review_passed: "reviewed it and sent it for approval",
  first_approved: "gave the first approval",
  approved: "gave the final approval",
  rejected: "rejected it",
  completed: "marked it done",
  cancelled: "cancelled it",
  reviewed: "reviewed it",
  changes_requested: "asked for changes",
  reopened: "reopened it for changes",
  resubmitted: "changed it and resubmitted it",
  voided: "voided it",
  commented: "commented",
  edit_requested: "asked to edit it",
  edit_granted: "granted the edit",
  edit_declined: "declined the edit",
  edited: "edited it",
  payment_requested: "asked to add a payment",
  payment_granted: "granted adding a payment",
  payment_declined: "declined adding a payment",
  payment_added: "added a payment",
  payment_confirmed: "confirmed a payment was received",
  payment_not_received: "said a payment was not received",
  recommended: "recommended it to the ED",
  sent_back: "sent it back for changes",
  paid_out: "marked it paid out",
  refund_requested: "asked for a refund of it",
  refund_approved: "Refund approved",
};
const EVENT_ICON: Record<RequestEvent["action"], typeof Send> = {
  submitted: Send,
  sent_for_approval: Send,
  review_passed: ClipboardCheck,
  first_approved: ShieldCheck,
  approved: ShieldCheck,
  rejected: ShieldX,
  completed: CheckCircle2,
  cancelled: Ban,
  reviewed: ClipboardCheck,
  changes_requested: Undo2,
  reopened: RotateCcw,
  resubmitted: Pencil,
  voided: Eraser,
  commented: MessageSquare,
  edit_requested: FilePen,
  edit_granted: FileCheck,
  edit_declined: FileX,
  edited: Pencil,
  payment_requested: HandCoins,
  payment_granted: FileCheck,
  payment_declined: FileX,
  payment_added: Banknote,
  payment_confirmed: CircleCheck,
  payment_not_received: CircleX,
  recommended: Stamp,
  sent_back: Undo2,
  paid_out: Banknote,
  refund_requested: Undo,
  refund_approved: Undo,
};

function when(iso: string) {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function day(date: string) {
  return new Date(`${date}T00:00:00`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

/** Which file is being opened (for its spinner). */
const fileBusy = (payment: string | undefined, file: number) => `evidence-${payment ?? "request"}-${file}`;
const naira = (value: string | null) => (value === null ? "—" : formatMoney(value, "NGN"));
/** An amount typed in another currency, then its Naira amount: "USD 100.00 · ₦150,000.00". */
const both = (foreign: string | null, currency: string, local: string | null) =>
  currency && foreign !== null ? `${formatMoney(foreign, currency)} · ${naira(local)}` : naira(local);
/** "₦1,500 per USD" */
const rateText = (rate: string | null, currency: string) =>
  `₦${rate === null ? "—" : Number(rate).toLocaleString("en-NG", { maximumFractionDigits: 6 })} per ${currency}`;

/** A panel of the page: a heading and its content. The page's only container. */
function Panel({ title, action, children, className }: { title: string; action?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn("rounded-xl border border-border bg-card p-5 shadow-xs sm:p-6", className)}>
      <div className="mb-4 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-foreground">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function Detail({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("min-w-0", className)}>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-sm text-foreground break-words">{children || <span className="text-muted-foreground">—</span>}</dd>
    </div>
  );
}

type Stage = { label: string; state: "done" | "current" | "todo" | "stopped"; who?: string; at?: string };

/** Where the request is: submitted, the approvals it needed, then the daily review and the day's close (or where it stopped). */
function stages(request: ServiceRequestDetail, history: RequestEvent[]): Stage[] {
  const find = (action: RequestEvent["action"]) => history.find((event) => event.action === action);
  // A request sent back starts again: only the decisions since count.
  const lastSentBack = request.decisions.map((d) => d.decision).lastIndexOf("sent_back");
  const round = request.decisions.slice(lastSentBack + 1);
  const decided = (stage: "review" | "first" | "recommend" | "final") => round.find((d) => d.stage === stage);
  const isRefund = request.service === "refund";
  const submitted = find("submitted") ?? find("sent_for_approval");
  const list: Stage[] = [
    { label: "Submitted", state: "done", who: request.submitted_by.full_name, at: submitted?.created_at ?? request.created_at },
  ];
  const wentForApproval =
    isRefund || Boolean(find("sent_for_approval")) || request.decisions.length > 0 || request.status === "pending_approval";
  const stopped = request.status === "rejected" || request.status === "cancelled" || request.status === "voided";

  if (request.status === "sent_back") {
    const back = request.decisions[lastSentBack];
    // The steps passed in the round it was sent back from.
    const before = request.decisions.slice(0, lastSentBack);
    const roundStart = before.map((d) => d.decision).lastIndexOf("sent_back") + 1;
    for (const decision of before.slice(roundStart)) {
      if (decision.decision !== "approved") continue;
      const label = { review: "Reviewed", first: "First approval", recommend: "Recommended", final: "ED's approval" }[
        decision.stage
      ];
      list.push({ label, state: "done", who: decision.decided_by.full_name, at: decision.created_at });
    }
    list.push({ label: "Sent back", state: "stopped", who: back?.decided_by.full_name, at: back?.created_at });
    list.push({ label: "Changes", state: "current" });
    return list;
  }
  if (wentForApproval) {
    // The head of Operations reviews first (2026-12-18); requests approved before then have no such step.
    const reviewed = !find("sent_for_approval") || Boolean(decided("review")) || request.approval_stage === "review";
    const steps = [
      ...(reviewed ? ([["review", "Review"]] as const) : []),
      ["first", "First approval"] as const,
      ...(isRefund ? ([["recommend", "Internal Control"]] as const) : []),
      ["final", "ED's approval"] as const,
    ];
    for (const [stage, label] of steps) {
      const decision = decided(stage);
      if (decision?.decision === "approved") {
        list.push({
          label: stage === "recommend" ? "Recommended" : stage === "review" ? "Reviewed" : label,
          state: "done",
          who: decision.decided_by.full_name,
          at: decision.created_at,
        });
      } else if (decision?.decision === "rejected") {
        list.push({ label: "Rejected", state: "stopped", who: decision.decided_by.full_name, at: decision.created_at });
        return list;
      } else if (stopped) {
        break;
      } else {
        list.push({ label, state: request.approval_stage === stage ? "current" : "todo" });
      }
    }
  }
  if (request.status === "cancelled") {
    const event = find("cancelled");
    list.push({ label: "Cancelled", state: "stopped", who: event?.actor?.full_name, at: event?.created_at });
  } else if (request.status === "voided") {
    const event = find("voided");
    list.push({ label: "Voided", state: "stopped", who: event?.actor?.full_name, at: event?.created_at });
  } else if (request.status !== "rejected") {
    const reviewed = request.review_status === "reviewed";
    // The head of Operations' review before the approvals is the review: it is not shown twice.
    // Only a later change or payment brings it back to be reviewed again.
    const reviewedFirst = wentForApproval && (request.approval_stage === "review" || decided("review")?.decision === "approved");
    if (reviewedFirst && (request.review_status !== "awaiting" || request.approval_stage !== "")) {
      if (request.review_status === "changes_requested") list.push({ label: "Changes requested", state: "current" });
    } else if (reviewedFirst) {
      list.push({ label: "Review again", state: "current" });
    } else if (reviewed) {
      list.push({ label: "Reviewed", state: "done", who: request.reviewed_by?.full_name, at: request.reviewed_at ?? undefined });
    } else if (request.review_status === "changes_requested") {
      list.push({ label: "Changes requested", state: "current" });
    } else {
      list.push({ label: "Review", state: request.review_status === "awaiting" ? "current" : "todo" });
    }
    // A refund transfer is paid out once it is reviewed.
    if (isRefund && request.refund?.method === "transfer") {
      const paid = request.refund.payout_status === "paid_out";
      list.push({
        label: paid ? "Paid out" : "Payout",
        state: paid ? "done" : reviewed && request.refund.payout_status === "awaiting" ? "current" : "todo",
        who: request.refund.paid_out_by?.full_name,
        at: request.refund.paid_out_at ?? undefined,
      });
    }
  }
  return list;
}

function ProgressTrack({ items }: { items: Stage[] }) {
  return (
    <ol className="grid gap-3 sm:flex sm:gap-0" aria-label="Progress">
      {items.map((item, index) => {
        const last = index === items.length - 1;
        return (
          <li
            key={`${item.label}-${index}`}
            className={cn("flex items-start gap-3 sm:flex-col sm:gap-2", last ? "sm:flex-none" : "sm:min-w-0 sm:flex-1")}
          >
            {/* The circle, and on wide screens the line from it to the next circle. */}
            <div className="flex items-center sm:w-full">
              <span
                className={cn(
                  "flex size-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
                  item.state === "done" && "bg-[#0d47a1] text-white dark:bg-[#38bdf8] dark:text-[#0a0a0b]",
                  item.state === "current" && "border-2 border-[#0d47a1] text-[#0d47a1] dark:border-[#38bdf8] dark:text-[#38bdf8]",
                  item.state === "todo" && "border border-border text-muted-foreground",
                  item.state === "stopped" && "bg-[#dc2626] text-white",
                )}
                aria-hidden="true"
              >
                {item.state === "done" ? (
                  <Check className="size-3.5" />
                ) : item.state === "stopped" ? (
                  <X className="size-3.5" />
                ) : item.state === "current" ? (
                  <span className="size-2 rounded-full bg-current" />
                ) : (
                  index + 1
                )}
              </span>
              {!last ? (
                <span
                  aria-hidden="true"
                  className={cn(
                    "mx-2 hidden h-px flex-1 sm:block",
                    item.state === "done" ? "bg-[#0d47a1]/50 dark:bg-[#38bdf8]/50" : "bg-border",
                  )}
                />
              ) : null}
            </div>
            <span className="block min-w-0 sm:w-full sm:pr-4">
              <span
                className={cn(
                  "block text-sm font-medium",
                  item.state === "todo" ? "text-muted-foreground" : item.state === "stopped" ? "text-destructive-text" : "text-foreground",
                )}
              >
                {item.label}
                <span className="sr-only">
                  {item.state === "done"
                    ? " (done)"
                    : item.state === "current"
                      ? " (in progress)"
                      : item.state === "todo"
                        ? " (to come)"
                        : " (stopped here)"}
                </span>
              </span>
              {item.who || item.at ? (
                <>
                  {item.who ? (
                    <span className="block truncate text-xs text-muted-foreground" title={item.who}>
                      {item.who}
                    </span>
                  ) : null}
                  {item.at ? <span className="block truncate text-xs text-muted-foreground">{when(item.at)}</span> : null}
                </>
              ) : item.state === "current" ? (
                <span className="block text-xs text-muted-foreground">Waiting</span>
              ) : null}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function PeopleList({ label, names }: { label: [string, string]; names: string[] }) {
  return (
    <div className="mt-5 border-t border-border pt-5">
      <p className="text-xs text-muted-foreground">{names.length === 1 ? label[0] : `${label[1]} (${names.length})`}</p>
      <ol className="mt-2 grid gap-x-6 gap-y-1.5 sm:grid-cols-2">
        {names.map((name, index) => (
          <li key={`${name}-${index}`} className="flex items-baseline gap-2.5 text-sm text-foreground">
            <span className="w-4 shrink-0 text-right text-xs tabular-nums text-muted-foreground">{index + 1}</span>
            {name}
          </li>
        ))}
      </ol>
    </div>
  );
}

/**
 * Each person's prices (2026-12-09), when there are several: the request's (or
 * a component's) prices are their totals. Amounts as typed, then in Naira.
 */
function PersonPriceTable({
  people,
  pricingCurrency,
  discountCurrency,
  className,
}: {
  people: PersonPrices[] | null;
  pricingCurrency: string;
  discountCurrency: string;
  className?: string;
}) {
  if (!people || people.length < 2) return null;
  const discount = people.some((person) => person.published_fare);
  const cell = "px-3 py-2 text-right tabular-nums whitespace-nowrap";
  return (
    <div className={cn("overflow-x-auto rounded-lg border border-border", className)}>
      <table className="w-full text-sm">
        <caption className="sr-only">Prices per person</caption>
        <thead className="bg-muted/40 text-xs text-muted-foreground">
          <tr>
            <th scope="col" className="px-3 py-2 text-left font-medium">Person</th>
            {discount ? (
              <>
                <th scope="col" className={cn(cell, "font-medium")}>Published fare</th>
                <th scope="col" className={cn(cell, "font-medium")}>Commission given</th>
              </>
            ) : null}
            <th scope="col" className={cn(cell, "font-medium")}>Selling</th>
            <th scope="col" className={cn(cell, "font-medium")}>Cost</th>
            <th scope="col" className={cn(cell, "font-medium")}>Revenue</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {people.map((person, index) => (
            <tr key={`${person.name}-${index}`}>
              <th scope="row" className="px-3 py-2 text-left font-medium text-foreground">
                <span className="mr-2 text-xs tabular-nums text-muted-foreground">{index + 1}</span>
                {person.name}
              </th>
              {discount ? (
                <>
                  <td className={cell}>{both(person.foreign_published_fare ?? null, discountCurrency, person.published_fare ?? null)}</td>
                  <td className={cell}>{both(person.foreign_commission_given ?? null, discountCurrency, person.commission_given ?? null)}</td>
                </>
              ) : null}
              <td className={cell}>{both(person.foreign_selling_price, pricingCurrency, person.selling_price)}</td>
              <td className={cell}>{both(person.foreign_cost_price, pricingCurrency, person.cost_price)}</td>
              <td className={cn(cell, isNegative(person.revenue ?? "0") ? "text-destructive-text" : "text-success-text")}>
                {both(person.foreign_revenue, pricingCurrency, person.revenue)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const COMPONENT_NAME: Record<PackageComponent["kind"], string> = {
  ticket: "Flight",
  hotel: "Hotel",
  visa: "Visa",
  other_service: "Other service",
};
const COMPONENT_ICON = { ticket: Plane, hotel: BedDouble, visa: FileCheck2, other_service: Sparkles } as const;

/** A component's own fields, labelled as on its standalone request. */
function componentRows(component: PackageComponent): Array<[string, string]> {
  const d = component.details;
  const t = (name: string) => (typeof d[name] === "string" ? (d[name] as string) : "");
  const names = (name: string) => (Array.isArray(d[name]) ? (d[name] as string[]).join(", ") : "");
  const dates = (a: string, b: string) => [t(a), t(b)].filter(Boolean).map(day).join(" – ");
  if (component.kind === "ticket") {
    return [
      ["Passengers", names("passengers")],
      ["Airline", t("airline")],
      ["PNR", t("pnr")],
      ...((Array.isArray(d.flights)
        ? [["Flights", (d.flights as Flight[]).map((flight) => `${flight.route}, ${day(flight.date)}`).join("\n")]]
        : [
            ["Route", t("route")],
            ["Travel", dates("departure_date", "return_date")],
          ]) as Array<[string, string]>),
      ["Vendor / processing agent", t("vendor")],
      ...((t("published_fare")
        ? [
            ...(t("discount_currency") ? [["Discount currency", rateText(t("discount_rate"), t("discount_currency"))]] : []),
            ["Published fare", both(t("foreign_published_fare") || null, t("discount_currency"), t("published_fare"))],
            ["Commission given", both(t("foreign_commission_given") || null, t("discount_currency"), t("commission_given"))],
            ["Balance commission", both(t("foreign_balance_commission") || null, t("discount_currency"), t("balance_commission"))],
          ]
        : []) as Array<[string, string]>),
    ];
  }
  if (component.kind === "hotel") {
    return [
      ["Hotel", t("hotel_name")],
      ["Location", t("location")],
      ["Stay", dates("check_in", "check_out")],
      ["Room type", t("room_type")],
      ["Guests", names("guests")],
      ["Vendor / booking platform", t("vendor")],
    ];
  }
  if (component.kind === "visa") {
    return [
      ["Visa", [t("country"), t("visa_type")].filter(Boolean).join(", ")],
      ["Applicants", names("applicants")],
      ["Vendor / processing agent", t("vendor")],
    ];
  }
  return [
    ...((names("beneficiaries") ? [["People", names("beneficiaries")]] : []) as Array<[string, string]>),
    ["Service type", t("service_type")],
    ["Provider", t("provider")],
    ["Date", [t("service_date") ? day(t("service_date")) : "", t("duration")].filter(Boolean).join(" · ")],
    ["Vendor / supplier", t("vendor")],
  ];
}

function PackageDetailsPanel({ request }: { request: ServiceRequestDetail }) {
  const pkg = request.package!;
  const counts: Record<string, number> = {};
  return (
    <>
      <Panel title="Travel package">
        <p className="text-2xl font-semibold tracking-tight text-foreground">{pkg.package_name}</p>
        <p className="mt-1 text-sm text-muted-foreground">
          {day(pkg.travel_start)}
          {pkg.travel_end ? ` – ${day(pkg.travel_end)}` : " · one way"}
        </p>
        <dl className="mt-6 grid gap-x-6 gap-y-5 border-t border-border pt-5 sm:grid-cols-3">
          <Detail label="Client">{request.client_name}</Detail>
          <Detail label="Total travellers">{String(pkg.travellers.length)}</Detail>
          <Detail label="Primary vendor / coordinator">{pkg.primary_vendor}</Detail>
        </dl>
        <PeopleList label={["Traveller", "Travellers"]} names={pkg.travellers} />
      </Panel>

      <Panel title={`Components (${request.components.length})`}>
        <ol className="space-y-4">
          {request.components.map((component) => {
            counts[component.kind] = (counts[component.kind] ?? 0) + 1;
            const Icon = COMPONENT_ICON[component.kind];
            return (
              <li key={component.id} className="rounded-lg border border-border">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
                  <span className="flex items-center gap-2 text-sm font-semibold text-foreground">
                    <span className="flex size-7 items-center justify-center rounded-md bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]">
                      <Icon className="size-4" aria-hidden="true" />
                    </span>
                    {COMPONENT_NAME[component.kind]} {counts[component.kind]}
                  </span>
                  <span className="text-xs tabular-nums text-muted-foreground">
                    Selling{" "}
                    <span className="font-semibold text-foreground">
                      {both(component.foreign_selling_price, request.pricing_currency, component.selling_price)}
                    </span>{" "}
                    · Cost {both(component.foreign_cost_price, request.pricing_currency, component.cost_price)}
                  </span>
                </div>
                <dl className="grid gap-x-6 gap-y-3 p-4 sm:grid-cols-2 xl:grid-cols-3">
                  {componentRows(component).map(([label, value]) => (
                    <Detail key={label} label={label}>
                      <span className="whitespace-pre-line">{value}</span>
                    </Detail>
                  ))}
                </dl>
                <PersonPriceTable
                  people={component.participant_prices}
                  pricingCurrency={request.pricing_currency}
                  discountCurrency={typeof component.details.discount_currency === "string" ? component.details.discount_currency : ""}
                  className="mx-4 mb-4"
                />
              </li>
            );
          })}
        </ol>
      </Panel>
    </>
  );
}

/** A route's airports with arrows between them. */
function RouteStops({ route, className }: { route: string; className: string }) {
  const stops = route.split("-");
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2" aria-label={`Route ${route}`}>
      {stops.map((stop, index) => (
        <Fragment key={`${stop}-${index}`}>
          <span className={cn("font-mono font-semibold tracking-wide text-foreground", className)}>{stop}</span>
          {index < stops.length - 1 ? <ArrowRight className="size-4 text-muted-foreground" aria-hidden="true" /> : null}
        </Fragment>
      ))}
    </div>
  );
}

/** The service's own details: the ticket, the visa, the hotel stay or the service. */
function ServiceDetails({ request }: { request: ServiceRequestDetail }) {
  const party = <Detail label={request.party_type === "affiliate" ? "Affiliate" : "Client"}>{request.client_name}</Detail>;
  const big = "text-2xl font-semibold tracking-tight text-foreground";
  if (request.ticket) {
    const ticket = request.ticket;
    return (
      <Panel title="Ticket">
        {ticket.flights ? (
          <ol aria-label="Flights" className="space-y-3">
            {ticket.flights.map((flight, index) => (
              <li key={index} className="flex gap-3">
                <span className="w-5 shrink-0 pt-0.5 text-sm text-muted-foreground tabular-nums">{index + 1}.</span>
                <div className="min-w-0">
                  <RouteStops route={flight.route} className="text-lg" />
                  <p className="text-sm text-muted-foreground">{day(flight.date)}</p>
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <>
            <RouteStops route={ticket.route} className="text-2xl" />
            <p className="mt-1 text-sm text-muted-foreground">
              {day(ticket.departure_date)}
              {ticket.return_date ? ` – ${day(ticket.return_date)}` : " · one way"}
            </p>
          </>
        )}
        <dl className="mt-6 grid gap-x-6 gap-y-5 border-t border-border pt-5 sm:grid-cols-2 xl:grid-cols-4">
          {party}
          <Detail label="Airline">{ticket.airline}</Detail>
          <Detail label="PNR">
            <span className="font-mono tracking-wide">{ticket.pnr}</span>
          </Detail>
          <Detail label="Vendor / processing agent">{ticket.vendor}</Detail>
        </dl>
        <PeopleList label={["Passenger", "Passengers"]} names={ticket.passengers} />
      </Panel>
    );
  }
  if (request.visa) {
    const visa = request.visa;
    return (
      <Panel title="Visa">
        <p className={big}>{visa.country}</p>
        <p className="mt-1 text-sm text-muted-foreground">{visa.visa_type}</p>
        <dl className="mt-6 grid gap-x-6 gap-y-5 border-t border-border pt-5 sm:grid-cols-2">
          {party}
          <Detail label="Vendor / processing agent">{visa.vendor}</Detail>
        </dl>
        <PeopleList label={["Applicant", "Applicants"]} names={visa.applicants} />
      </Panel>
    );
  }
  if (request.hotel) {
    const hotel = request.hotel;
    return (
      <Panel title="Hotel booking">
        <p className={big}>{hotel.hotel_name}</p>
        <p className="mt-1 text-sm text-muted-foreground">{hotel.location}</p>
        <dl className="mt-6 grid gap-x-6 gap-y-5 border-t border-border pt-5 sm:grid-cols-2 xl:grid-cols-4">
          {party}
          <Detail label="Check-in">{day(hotel.check_in)}</Detail>
          <Detail label="Check-out">{day(hotel.check_out)}</Detail>
          <Detail label="Vendor / booking platform">{hotel.vendor}</Detail>
          {hotel.room_type ? <Detail label="Room type">{hotel.room_type}</Detail> : null}
        </dl>
        <PeopleList label={["Guest", "Guests"]} names={hotel.guests} />
      </Panel>
    );
  }
  if (request.package) {
    return <PackageDetailsPanel request={request} />;
  }
  if (request.other_service) {
    const other = request.other_service;
    return (
      <Panel title="Service">
        <p className={big}>{other.service_type}</p>
        <p className="mt-1 text-sm text-muted-foreground">
          {day(other.service_date)} · {other.duration}
        </p>
        <dl className="mt-6 grid gap-x-6 gap-y-5 border-t border-border pt-5 sm:grid-cols-2 xl:grid-cols-3">
          {party}
          <Detail label="Service provider / company">{other.provider}</Detail>
          <Detail label="Vendor / supplier">{other.vendor}</Detail>
        </dl>
        {other.beneficiaries?.length ? <PeopleList label={["Person", "People"]} names={other.beneficiaries} /> : null}
      </Panel>
    );
  }
  return null;
}

/** A refund's own figures and details, beside the transaction it refunds. */
function RefundPanel({ request }: { request: ServiceRequestDetail }) {
  const refund = request.refund!;
  const original = refund.original;
  const currency = request.pricing_currency;
  const typed = (value: string | null) => (value === null ? "—" : currency ? formatMoney(value, currency) : naira(value));
  return (
    <>
      <Panel title="Refund">
        <p className="text-xs text-muted-foreground">Amount to refund</p>
        <p className="mt-1 text-3xl font-semibold tracking-tight tabular-nums text-foreground">
          {typed(request.foreign_selling_price ?? request.selling_price)}
        </p>
        {currency ? (
          <p className="mt-0.5 text-xs tabular-nums text-muted-foreground">
            {naira(request.selling_price)} at {rateText(request.pricing_rate, currency)}
          </p>
        ) : null}
        <dl className="mt-6 grid gap-x-6 gap-y-5 border-t border-border pt-5 sm:grid-cols-3">
          <Detail label="Airline / vendor refund">{typed(refund.vendor_refund)}</Detail>
          <Detail label="Service charge">{typed(refund.service_charge)}</Detail>
          {/* No longer asked (2026-12-21): shown on older refunds that have it. */}
          {refund.cancellation_charge !== null ? <Detail label="Cancellation charge">{typed(refund.cancellation_charge)}</Detail> : null}
        </dl>
        <dl className="mt-5 grid gap-x-6 gap-y-5 border-t border-border pt-5 sm:grid-cols-2">
          <Detail label="Payee">{refund.payee_name}</Detail>
          <Detail label="Payment purpose">{refund.payment_purpose}</Detail>
          <Detail label="Client approval obtained">{refund.client_approval ? "Yes" : "No"}</Detail>
          <Detail label="Refund by">{REFUND_METHOD_LABELS[refund.method]}</Detail>
          {refund.method === "transfer" ? (
            <>
              <Detail label="Recipient bank">{refund.bank_name}</Detail>
              <Detail label="Account">
                <span className="font-mono tracking-wide">{refund.account_number}</span> · {refund.account_name}
              </Detail>
            </>
          ) : null}
        </dl>
        <div className="mt-5 border-t border-border pt-5">
          <p className="text-xs text-muted-foreground">Reason</p>
          <p className="mt-1 text-sm text-foreground whitespace-pre-wrap break-words">{refund.reason}</p>
        </div>
      </Panel>

      <Panel
        title="Transaction refunded"
        action={
          <Link
            href={`/service-requests/requests/${original.id}`}
            className="text-xs text-[#0d47a1] hover:underline dark:text-[#38bdf8]"
          >
            Open {original.reference}
          </Link>
        }
      >
        <p className="text-sm font-medium text-foreground break-words">{original.title}</p>
        <dl className="mt-4 grid gap-x-6 gap-y-5 sm:grid-cols-2 xl:grid-cols-4">
          <Detail label="Reference">
            <CopyReference reference={original.reference} />
          </Detail>
          <Detail label="Service">{SERVICES[original.service].label}</Detail>
          <Detail label="Date of initial payment">{original.first_paid_on ? when(original.first_paid_on) : "—"}</Detail>
          {original.pnr ? (
            <Detail label="PNR">
              <span className="font-mono tracking-wide">{original.pnr}</span>
            </Detail>
          ) : null}
          <Detail label="Original value">
            {original.pricing_currency && original.foreign_selling_price !== null
              ? `${formatMoney(original.foreign_selling_price, original.pricing_currency)} · ${naira(original.selling_price)}`
              : naira(original.selling_price)}
          </Detail>
          <Detail label={original.payment_type === "credit" ? "Charged to credit" : "Paid by the client"}>
            {formatMoney(original.paid.amount, original.paid.currency)}
          </Detail>
        </dl>
      </Panel>
    </>
  );
}

/** A transaction's refunds, on its own page. */
function RefundsPanel({ request }: { request: ServiceRequestDetail }) {
  if (!request.refunds.length) return null;
  return (
    <Panel title={`Refunds (${request.refunds.length})`}>
      <ul className="space-y-2">
        {request.refunds.map((refund) => (
          <li
            key={refund.id}
            className="relative flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border px-3 py-2.5 transition-colors hover:bg-muted/40"
          >
            <span className="min-w-0">
              <span className="flex items-center gap-1 text-sm text-foreground">
                <Link
                  href={`/service-requests/requests/${refund.id}`}
                  aria-label={`Open ${refund.reference}`}
                  className="absolute inset-0 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
                <CopyReference reference={refund.reference} className="relative" />
              </span>
              <span className="block text-xs text-muted-foreground">{when(refund.created_at)}</span>
            </span>
              <span className="flex items-center gap-2">
                <span className="text-sm font-medium tabular-nums text-foreground">
                  {refund.pricing_currency && refund.foreign_selling_price !== null
                    ? formatMoney(refund.foreign_selling_price, refund.pricing_currency)
                    : naira(refund.selling_price)}
                </span>
                <RequestStatusBadge status={refund.status} stage={refund.approval_stage} />
              </span>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

type ReasonAction =
  | "reject"
  | "cancel"
  | "change"
  | "void"
  | "edit"
  | "decline_edit"
  | "not_received"
  | "recommend"
  | "send_back";

/** How many of the latest entries show before "Show all". */
const LATEST_ACTIVITY = 4;

/** The request's history, newest first. */
function ActivityList({ id, events }: { id: string; events: RequestEvent[] }) {
  return (
    <ol id={id} className="relative space-y-4 before:absolute before:left-3.5 before:top-2 before:bottom-2 before:w-px before:bg-border">
      {events.map((event) => {
        const Icon = EVENT_ICON[event.action];
        return (
          <li key={event.id} className="relative flex gap-3">
            <span className="relative flex size-7 shrink-0 items-center justify-center rounded-full border border-border bg-card text-muted-foreground">
              <Icon className="size-3.5" aria-hidden="true" />
            </span>
            <div className="min-w-0 pt-0.5">
              <p className="text-sm text-foreground">
                <span className="font-medium">{event.actor?.full_name ?? "Someone"}</span> {EVENT_TEXT[event.action]}
                {event.urgent ? (
                  <Badge variant="warning" className="ml-1.5 align-middle">
                    Urgent
                  </Badge>
                ) : null}
              </p>
              <p className="text-xs text-muted-foreground">{when(event.created_at)}</p>
              {event.note ? (
                <p
                  className={cn(
                    "mt-1 break-words whitespace-pre-wrap",
                    event.action === "commented"
                      ? "rounded-md bg-muted/60 px-2.5 py-1.5 text-sm text-foreground"
                      : "text-xs text-foreground/80",
                  )}
                >
                  {event.note}
                </p>
              ) : null}
              {event.changes && event.changes.length ? (
                <ul className="mt-1.5 space-y-1 text-xs text-muted-foreground">
                  {event.changes.map(([label, before, after]) => (
                    <li key={label} className="break-words">
                      <span className="font-medium text-foreground">{label}</span>: {before || "(empty)"} →{" "}
                      <span className="text-foreground">{after || "(empty)"}</span>
                    </li>
                  ))}
                </ul>
              ) : event.action === "resubmitted" ? (
                <p className="mt-1 text-xs text-muted-foreground">Nothing was changed.</p>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

export default function RequestDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [request, setRequest] = useState<ServiceRequestDetail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [reasonFor, setReasonFor] = useState<ReasonAction | null>(null);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState("");
  const [confirmApprove, setConfirmApprove] = useState(false);
  // Optional comment on an approval or the head of Operations' review (2026-12-18).
  const [approveComment, setApproveComment] = useState("");
  const [history, setHistory] = useState<RequestEvent[]>([]);
  const [historyPage, setHistoryPage] = useState(1);
  const [historyMore, setHistoryMore] = useState(false);
  const [historyCount, setHistoryCount] = useState(0);
  const [allActivity, setAllActivity] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [comment, setComment] = useState("");
  // Comments are urgent (also emailed) unless unticked (2026-12-18).
  const [urgent, setUrgent] = useState(true);
  const [addingPayment, setAddingPayment] = useState(false);
  const [payingOut, setPayingOut] = useState(false);
  const [commentError, setCommentError] = useState("");

  useEffect(() => {
    let cancelled = false;
    fetchRequest(id)
      .then((data) => !cancelled && (setRequest(data), setError("")))
      .catch((err) => !cancelled && setError(extractApiErrorMessage(err, "This request could not be loaded.")));
    return () => {
      cancelled = true;
    };
  }, [id, reloadKey]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setHistoryLoading(true);
      try {
        const data = await fetchRequestHistory(id, historyPage);
        if (cancelled) return;
        setHistory((current) => (historyPage === 1 ? data.results : [...current, ...data.results]));
        setHistoryMore(hasNextPage(data));
        setHistoryCount(data.count);
      } catch {
        // The history is secondary; the request itself still shows.
      } finally {
        if (!cancelled) setHistoryLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [id, historyPage, reloadKey]);

  async function act(name: string, run: () => Promise<ServiceRequestDetail>, done: string) {
    setBusy(name);
    try {
      setRequest(await run());
      setHistoryPage(1);
      setReloadKey((key) => key + 1);
      toast.success(done);
      return true;
    } catch (err) {
      toast.error(extractApiErrorMessage(err, "That did not go through. Refresh and try again."));
      return false;
    } finally {
      setBusy(null);
    }
  }

  async function submitReason() {
    if (!request || !reasonFor) return;
    if (!reason.trim()) {
      setReasonError(reasonFor === "recommend" ? "Add a comment for the ED." : "Give a reason.");
      return;
    }
    const ok =
      reasonFor === "reject"
        ? await act(
            "reject",
            () => rejectRequest(request.id, reason.trim()),
            request.held_change ? "Change rejected. The transaction stays as it was." : "Request rejected.",
          )
        : reasonFor === "change"
          ? await act("change", () => requestChange(request.id, reason.trim()), "Sent back to the submitter for changes.")
          : reasonFor === "void"
            ? await act("void", () => voidRequest(request.id, reason.trim()), "Transaction voided.")
            : reasonFor === "edit"
              ? await act("edit", () => requestEdit(request.id, reason.trim()), "Asked. You are told when it is granted or declined.")
              : reasonFor === "not_received"
                ? await act(
                    "not_received",
                    () => paymentNotReceived(request.id, paymentsToCheck(request)[0], reason.trim()),
                    "Marked not received. The submitter and the head of Operations are told.",
                  )
              : reasonFor === "decline_edit"
                ? await act("decline_edit", () => declineEdit(request.id, reason.trim()), "Edit declined.")
              : reasonFor === "recommend"
                ? await act("recommend", () => recommendRefund(request.id, reason.trim()), "Recommended to the ED.")
              : reasonFor === "send_back"
                ? await act("send_back", () => sendBackRequest(request.id, reason.trim()), "Sent back to the submitter.")
            : await act("cancel", () => cancelRequest(request.id, reason.trim()), "Request cancelled.");
    if (ok) {
      setReasonFor(null);
      setReason("");
    }
  }

  async function submitComment(event: React.FormEvent) {
    event.preventDefault();
    if (!request) return;
    const text = comment.trim();
    if (!text) {
      setCommentError("Write a comment first.");
      return;
    }
    setBusy("comment");
    try {
      const added = await addComment(request.id, text, urgent);
      // Newest first, as the history is listed.
      setHistory((current) => [added, ...current]);
      setHistoryCount((current) => current + 1);
      setComment("");
      setUrgent(true);
    } catch (err) {
      setCommentError(extractApiErrorMessage(err, "The comment was not saved. Try again."));
    } finally {
      setBusy(null);
    }
  }

  /** Opens a proof file: the request's (no `payment`), a later payment's, or "payout"; `file` from 1. */
  async function openEvidence(payment?: string, file = 1) {
    if (!request) return;
    setBusy(fileBusy(payment, file));
    try {
      window.open(await evidenceLink(request.id, payment, file), "_blank", "noopener");
    } catch (err) {
      toast.error(extractApiErrorMessage(err, "The file could not be opened."));
    } finally {
      setBusy(null);
    }
  }

  if (error && !request) {
    return <PageErrorCard title="Request not available" message={error} onRetry={() => setReloadKey((key) => key + 1)} />;
  }
  if (!request) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-96 max-w-full" />
        <Skeleton className="h-20 rounded-xl" />
        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
          <Skeleton className="h-80 rounded-xl" />
          <Skeleton className="h-80 rounded-xl" />
        </div>
      </div>
    );
  }

  const ticket = request.ticket;
  /** A price in the pricing currency (as typed), or in Naira. */
  const inPricing = (foreign: string | null, local: string) =>
    request.pricing_currency && foreign !== null ? formatMoney(foreign, request.pricing_currency) : naira(local);
  const allowed = request.allowed;
  const credit = request.credit;
  const pending = request.status === "pending_approval";
  const stage = request.approval_stage;
  const approveLabel =
    stage === "review" ? "Send for approval" : stage === "first" ? "Give first approval" : "Give final approval";
  // Send back (the head of Operations' review and the approvals, 2026-12-18), reject (not at the review) and approve.
  const decisionButtons = (rejectLabel: string) =>
    allowed.approve || allowed.reject || allowed.send_back ? (
      <div className="flex flex-wrap gap-2 shrink-0">
        {allowed.send_back ? (
          <Button variant="outline" onClick={() => setReasonFor("send_back")} disabled={busy !== null}>
            <Undo2 className="mr-1.5 size-4" />
            Send back
          </Button>
        ) : null}
        {allowed.reject ? (
          <Button variant="outline" onClick={() => setReasonFor("reject")} disabled={busy !== null}>
            <ShieldX className="mr-1.5 size-4" />
            {rejectLabel}
          </Button>
        ) : null}
        {allowed.approve ? (
          <Button
            onClick={() => {
              setApproveComment("");
              setConfirmApprove(true);
            }}
            disabled={busy !== null}
            className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
          >
            <ShieldCheck className="mr-1.5 size-4" />
            {approveLabel}
          </Button>
        ) : null}
      </div>
    ) : null;
  const wentThrough = request.status === "submitted" || request.status === "approved";
  const closed = request.status === "cancelled" || request.status === "rejected" || request.status === "voided";
  const excess = request.excess_received;
  const owed = request.balance_due && Number(request.balance_due.amount) > 0 ? request.balance_due : null;
  // Tourism Accounts checks them one at a time, oldest first.
  const toCheck = paymentsToCheck(request)[0];
  const toCheckAmount = toCheck ? both(toCheck.foreign_amount, toCheck.currency, toCheck.amount) : "";
  const sentBack = request.decisions.filter((d) => d.decision === "sent_back").at(-1);
  const sentBackBy = sentBack?.decided_by.full_name ?? "";
  /** One button per file of an upload, each opening its file. */
  const fileButtons = (
    files: Array<{ file_name: string; content_type: string }>,
    label: string,
    payment?: string,
    tone: "blue" | "green" = "blue",
  ) =>
    files.map((file, index) => {
      const number = index + 1;
      const opening = busy === fileBusy(payment, number);
      const Icon = tone === "green" ? Banknote : file.content_type === "application/pdf" ? FileText : ImageIcon;
      return (
        <button
          key={`${file.file_name}-${number}`}
          type="button"
          onClick={() => openEvidence(payment, number)}
          disabled={opening}
          className="flex w-full items-center gap-3 rounded-lg border border-border px-3 py-2.5 text-left transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <span
            className={cn(
              "flex size-9 shrink-0 items-center justify-center rounded-md",
              tone === "green" ? "bg-[#16a34a]/10 text-success-text" : "bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]",
            )}
          >
            {opening ? <Loader2 className="size-4 animate-spin" /> : <Icon className="size-4" aria-hidden="true" />}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-xs text-muted-foreground">
              {label}
              {files.length > 1 ? ` · ${number} of ${files.length}` : ""}
            </span>
            <span className="block truncate text-sm font-medium text-foreground">{file.file_name}</span>
          </span>
          <ExternalLink className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        </button>
      );
    });
  const evidenceFiles = request.evidence_files?.length ? request.evidence_files : request.evidence ? [request.evidence] : [];
  const refund = request.refund;
  const refundAmount = refund
    ? request.pricing_currency && request.foreign_selling_price !== null
      ? formatMoney(request.foreign_selling_price, request.pricing_currency)
      : naira(request.selling_price)
    : "";

  return (
    <div className="space-y-6 max-w-full">
      <Link
        href="/service-requests/requests"
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" />
        All requests
      </Link>

      {/* Header: what it is, where it stands, and what you can do */}
      <header className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <CopyReference reference={request.reference} className="text-sm text-muted-foreground" />
            <RequestStatusBadge status={request.status} stage={request.approval_stage} />
            <ReviewBadge status={request.review_status} />
            <EditBadge status={request.edit_status} edited={request.edited_after_review} />
            <RefundBadge status={request.refund_status} />
            {refund?.payout_status === "awaiting" ? <Badge variant="warning">Awaiting payout</Badge> : null}
            {refund?.payout_status === "paid_out" ? <Badge variant="success">Paid out</Badge> : null}
            <Badge variant="secondary">{request.payment_type === "cash" ? "Cash" : "Credit"}</Badge>
            {request.party_type === "affiliate" ? <Badge variant="secondary">Affiliate</Badge> : null}
            {excess ? <Badge variant="warning">Overpaid</Badge> : null}
            {request.payment_status === "not_paid" || request.payment_status === "partially_paid" ? (
              <Badge variant="warning">{PAYMENT_STATUS_LABELS[request.payment_status]}</Badge>
            ) : null}
          </div>
          <h1 className="mt-2 text-xl font-bold tracking-tight text-foreground text-balance break-words sm:text-2xl">
            {request.title}
          </h1>
        </div>
        <div className="flex flex-wrap gap-2 shrink-0">
          {allowed.pay_out ? (
            <Button onClick={() => setPayingOut(true)} disabled={busy !== null} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              <Banknote className="mr-1.5 size-4" />
              Mark paid out
            </Button>
          ) : null}
          {allowed.refund ? (
            <Button asChild variant="outline">
              <Link href={`/service-requests/requests/new?refund_of=${request.id}`}>
                <Undo className="mr-1.5 size-4" />
                Request a refund
              </Link>
            </Button>
          ) : null}
          {allowed.resubmit ? (
            <Button asChild className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              <Link href={`/service-requests/requests/${request.id}/edit`}>
                <Pencil className="mr-1.5 size-4" />
                Make the changes
              </Link>
            </Button>
          ) : null}
          {allowed.request_change ? (
            <Button variant="outline" onClick={() => setReasonFor("change")} disabled={busy !== null}>
              <Undo2 className="mr-1.5 size-4" />
              Ask for changes
            </Button>
          ) : null}
          {allowed.review ? (
            <Button
              onClick={() => act("review", () => reviewRequest(request.id), "Marked reviewed.")}
              disabled={busy !== null}
              className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
            >
              {busy === "review" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <ClipboardCheck className="mr-1.5 size-4" />}
              Mark reviewed
            </Button>
          ) : null}
          {allowed.cancel ? (
            <Button variant="outline" onClick={() => setReasonFor("cancel")} disabled={busy !== null}>
              <XCircle className="mr-1.5 size-4" />
              Cancel request
            </Button>
          ) : null}
          {allowed.add_payment ? (
            <Button onClick={() => setAddingPayment(true)} disabled={busy !== null} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              <Banknote className="mr-1.5 size-4" />
              Add payment
            </Button>
          ) : null}
          {allowed.request_edit ? (
            <Button variant="outline" onClick={() => setReasonFor("edit")} disabled={busy !== null}>
              <FilePen className="mr-1.5 size-4" />
              Ask to edit
            </Button>
          ) : null}
          {allowed.void ? (
            <Button variant="outline" onClick={() => setReasonFor("void")} disabled={busy !== null}>
              <Eraser className="mr-1.5 size-4" />
              Void
            </Button>
          ) : null}
          {allowed.copy ? (
            <Button asChild className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              <Link href={`/service-requests/requests/new?from=${request.id}`}>
                <Copy className="mr-1.5 size-4" />
                New request from this one
              </Link>
            </Button>
          ) : null}
        </div>
      </header>

      <div className="rounded-xl border border-border bg-card px-5 py-4 shadow-xs sm:px-6">
        <ProgressTrack items={stages(request, history)} />
      </div>

      {pending && refund ? (
        <div className="flex flex-col gap-4 rounded-xl border border-amber-500/40 bg-amber-500/[0.07] p-5 md:flex-row md:items-center md:justify-between">
          <div>
            <p className="font-semibold text-foreground">
              {stage === "review"
                ? "Waiting for the head of Operations' review"
                : stage === "first"
                  ? "Waiting for the first approval"
                  : stage === "recommend"
                    ? "Waiting for Internal Control"
                    : "Waiting for the ED's final approval"}
            </p>
            <p className="mt-1 text-sm text-foreground/80">
              {stage === "review"
                ? "The head of Operations reviews it first, then sends it for approval or back for changes. Then a first approval, Internal Control's check and the ED's approval."
                : stage === "first"
                ? "The Sales supervisor, the Operations supervisor or the Tourism manager approves first. Internal Control then checks it before the ED sees it."
                : request.approval_stage === "recommend"
                  ? "Internal Control checks the figures, then recommends the refund to the ED or sends it back for changes."
                  : `Internal Control recommended it. The ED approves last; ${
                      refund.method === "credit_note"
                        ? "the amount then comes off what the client owes."
                        : "Tourism Accounts then pays it out."
                    }`}
            </p>
          </div>
          {allowed.recommend ? (
            <div className="flex gap-2 shrink-0">
              <Button variant="outline" onClick={() => setReasonFor("send_back")} disabled={busy !== null}>
                <Undo2 className="mr-1.5 size-4" />
                Send back
              </Button>
              <Button onClick={() => setReasonFor("recommend")} disabled={busy !== null} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
                <Stamp className="mr-1.5 size-4" />
                Recommend to the ED
              </Button>
            </div>
          ) : (
            decisionButtons("Reject")
          )}
        </div>
      ) : null}

      {request.status === "sent_back" ? (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/[0.07] p-5">
          <p className="font-semibold text-foreground">
            Sent back for changes
            {sentBackBy ? ` by ${sentBackBy}` : ""}
          </p>
          <p className="mt-1 text-sm text-foreground whitespace-pre-wrap break-words">{request.closed_reason}</p>
          <p className="mt-2 text-sm text-foreground/80">
            {allowed.resubmit
              ? "Make the changes and send it again. It starts again at the head of Operations' review."
              : "The submitter makes the changes; it then starts again at the head of Operations' review."}
          </p>
        </div>
      ) : null}

      {refund?.payout_status === "awaiting" ? (
        <div className="rounded-xl border border-[#0d47a1]/25 bg-[#0d47a1]/[0.05] p-5 dark:border-[#38bdf8]/30 dark:bg-[#38bdf8]/[0.06]">
          <p className="font-semibold text-foreground">
            {request.review_status === "reviewed" ? "Reviewed: waiting to be paid out" : "Approved: waiting for the review"}
          </p>
          <p className="mt-1 text-sm text-foreground/80">
            {request.review_status === "reviewed" ? "" : "Once the head of Operations reviews it, "}
            Tourism Accounts transfers {refundAmount} to{" "}
            {refund.account_name} ({refund.bank_name}, {refund.account_number}), then marks it paid out with the proof.
          </p>
        </div>
      ) : null}

      {request.held_change ? (
        <div className="flex flex-col gap-4 rounded-xl border border-amber-500/40 bg-amber-500/[0.07] p-5 md:flex-row md:items-start md:justify-between">
          <div className="min-w-0">
            <p className="font-semibold text-foreground">
              {stage === "review"
                ? "A change waiting for the head of Operations' review"
                : stage === "first"
                  ? "A change waiting for the first approval"
                  : "A change waiting for the ED's final approval"}
            </p>
            <p className="mt-1 text-sm text-foreground/80">
              {request.held_change.created_by?.full_name ?? "The submitter"} changed this transaction.{" "}
              {request.held_change.reason} Until the change is approved, the transaction stays as it was
              {request.payment_type === "credit" ? ", and so does the client's balance" : ""}. If it is rejected,
              nothing changes.
            </p>
            {request.held_change.changes.length ? (
              <ul className="mt-2 space-y-1 text-xs text-muted-foreground">
                {request.held_change.changes.map(([label, before, after]) => (
                  <li key={label} className="break-words">
                    <span className="font-medium text-foreground">{label}</span>: {before || "(empty)"} →{" "}
                    <span className="text-foreground">{after || "(empty)"}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
          {decisionButtons("Reject the change")}
        </div>
      ) : null}

      {pending && !refund ? (
        <div className="flex flex-col gap-4 rounded-xl border border-amber-500/40 bg-amber-500/[0.07] p-5 md:flex-row md:items-center md:justify-between">
          <div>
            <p className="font-semibold text-foreground">
              {stage === "review"
                ? "Waiting for the head of Operations' review"
                : stage === "first"
                  ? "Waiting for the first approval"
                  : "Waiting for the ED's final approval"}
            </p>
            <p className="mt-1 text-sm text-foreground/80">
              {request.payment_type === "cash"
                ? `Part paid${owed ? `: ${formatMoney(owed.amount, owed.currency)} still owed` : ""}${
                    request.pay_by ? `, to be paid by ${formatPayBy(request.pay_by)}` : ""
                  }. `
                : ""}
              {stage === "review"
                ? "The head of Operations reviews it first, then sends it for approval or back for changes."
                : stage === "first"
                  ? "The Sales supervisor, the Operations supervisor or the Tourism manager approves first, then the ED."
                  : request.payment_type === "cash"
                    ? "The first approval is given. The ED approves last."
                    : "The first approval is given. The ED approves last; the client's balance changes then."}
              {allowed.approve ? "" : ` The ${SERVICES[request.service].noun} is not started until then.`}
            </p>
          </div>
          {decisionButtons("Reject")}
        </div>
      ) : null}

      {request.review_status === "changes_requested" ? (
        <div className="rounded-xl border border-amber-500/40 bg-amber-500/[0.07] p-5">
          <p className="font-semibold text-foreground">The reviewer asked for changes</p>
          <p className="mt-1 text-sm text-foreground whitespace-pre-wrap">{request.review_note}</p>
          <p className="mt-2 text-sm text-foreground/80">
            {allowed.resubmit
              ? "Make the changes and resubmit it. It is then reviewed again."
              : "The submitter makes the changes and resubmits it. The day cannot be closed until it is reviewed again."}
          </p>
        </div>
      ) : null}

      {request.edit_status === "requested" ? (
        <div className="flex flex-col gap-4 rounded-xl border border-amber-500/40 bg-amber-500/[0.07] p-5 md:flex-row md:items-center md:justify-between">
          <div className="min-w-0">
            <p className="font-semibold text-foreground">
              {request.submitted_by.full_name} asked to edit this transaction
            </p>
            {request.edit_reason ? (
              <p className="mt-1 text-sm text-foreground whitespace-pre-wrap break-words">{request.edit_reason}</p>
            ) : null}
            <p className="mt-2 text-sm text-foreground/80">
              {!allowed.decide_edit
                ? "The head of Operations grants or declines it (the Tourism manager, for their own)."
                  : "Granting allows one round of changes, checked like a new request. It then comes back to you for review."}
            </p>
          </div>
          {allowed.decide_edit ? (
            <div className="flex gap-2 shrink-0">
              <Button variant="outline" onClick={() => setReasonFor("decline_edit")} disabled={busy !== null}>
                <FileX className="mr-1.5 size-4" />
                Decline
              </Button>
              <Button
                onClick={() =>
                  act(
                    "grant_edit",
                    () => grantEdit(request.id),
                    "Edit granted. The submitter is told.",
                  )
                }
                disabled={busy !== null}
                className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
              >
                {busy === "grant_edit" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <FileCheck className="mr-1.5 size-4" />}
                Grant edit
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {allowed.confirm_payment && toCheck ? (
        <div className="flex flex-col gap-4 rounded-xl border border-[#0d47a1]/25 bg-[#0d47a1]/[0.05] p-5 md:flex-row md:items-center md:justify-between dark:border-[#38bdf8]/30 dark:bg-[#38bdf8]/[0.06]">
          <div className="min-w-0">
            <p className="font-semibold text-foreground">Did this payment arrive?</p>
            <p className="mt-1 text-sm tabular-nums text-foreground">
              {toCheckAmount}
              {toCheck.payment ? " (a later payment)" : " (paid at submission)"}
            </p>
            <p className="mt-2 text-sm text-foreground/80">
              Check its proof against the bank account. If it did not arrive, it no longer counts and is owed again.
            </p>
          </div>
          <div className="flex flex-wrap gap-2 shrink-0">
            <Button variant="ghost" onClick={() => openEvidence(toCheck.payment ?? undefined)} disabled={busy !== null}>
              <ExternalLink className="mr-1.5 size-4" />
              Open proof
            </Button>
            <Button variant="outline" onClick={() => setReasonFor("not_received")} disabled={busy !== null}>
              <CircleX className="mr-1.5 size-4" />
              Not received
            </Button>
            <Button
              onClick={() =>
                act("confirm_payment", () => confirmPayment(request.id, toCheck), "Payment confirmed. The submitter is told.")
              }
              disabled={busy !== null}
              className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
            >
              {busy === "confirm_payment" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <CircleCheck className="mr-1.5 size-4" />}
              Confirm payment received
            </Button>
          </div>
        </div>
      ) : null}

      {request.edit_status === "granted" ? (
        <div className="rounded-xl border border-[#0d47a1]/25 bg-[#0d47a1]/[0.05] p-5 dark:border-[#38bdf8]/30 dark:bg-[#38bdf8]/[0.06]">
          <p className="font-semibold text-foreground">Edit granted</p>
          <p className="mt-1 text-sm text-foreground whitespace-pre-wrap break-words">{request.edit_reason}</p>
          <p className="mt-2 text-sm text-foreground/80">
            {allowed.resubmit
              ? "Make the changes: one round, checked like a new request. It then goes back to the head of Operations for review."
              : "The submitter makes the changes. It then comes back for review."}
            {" Tourism Accounts and everyone told about it hear of the change."}
          </p>
        </div>
      ) : null}

      {closed && request.closed_reason ? (
        <div className="rounded-xl border border-[#dc2626]/25 bg-[#dc2626]/[0.05] p-5">
          <p className="text-sm font-semibold text-foreground">{request.status === "rejected" ? "Why it was rejected" : request.status === "voided" ? "Why it was voided" : "Why it was cancelled"}</p>
          <p className="mt-1 text-sm text-foreground whitespace-pre-wrap">{request.closed_reason}</p>
        </div>
      ) : null}

      {/* What has happened, in the main body where everyone sees it (2026-12-21) */}
      <Panel title="Activity">
        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <div className="min-w-0">
            {historyLoading && history.length === 0 ? (
              <div className="space-y-3">
                <Skeleton className="h-10" />
                <Skeleton className="h-10" />
              </div>
            ) : (
              <ActivityList id="activity-list" events={allActivity ? history : history.slice(0, LATEST_ACTIVITY)} />
            )}
            {historyCount > LATEST_ACTIVITY ? (
              <div className="mt-4 flex flex-wrap gap-2">
                {allActivity && historyMore ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={historyLoading}
                    onClick={() => setHistoryPage((current) => current + 1)}
                  >
                    {historyLoading ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
                    Show older entries
                  </Button>
                ) : null}
                <Button
                  variant="ghost"
                  size="sm"
                  aria-expanded={allActivity}
                  aria-controls="activity-list"
                  onClick={() => setAllActivity((current) => !current)}
                >
                  {allActivity ? "Show only the latest" : `Show all ${historyCount}`}
                </Button>
              </div>
            ) : null}
          </div>
          <form onSubmit={submitComment} className="space-y-2 lg:border-l lg:border-border lg:pl-6">
            <Label htmlFor="comment" className="sr-only">
              Add a comment
            </Label>
            <Textarea
              id="comment"
              value={comment}
              maxLength={MAX_COMMENT}
              rows={3}
              placeholder="Add a comment"
              onChange={(event) => {
                setComment(event.target.value);
                setCommentError("");
              }}
              aria-invalid={Boolean(commentError)}
              aria-describedby={commentError ? "comment-error" : undefined}
            />
            {commentError ? (
              <p id="comment-error" className="text-xs text-destructive-text">
                {commentError}
              </p>
            ) : null}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={urgent}
                  onChange={(event) => setUrgent(event.target.checked)}
                  className="size-4 shrink-0 accent-[#0d47a1]"
                />
                {urgent
                  ? "Urgent: everyone involved is told and emailed."
                  : "Urgent: untick to tell everyone involved in the portal only, with no email."}
              </label>
              <Button type="submit" size="sm" variant="outline" disabled={busy !== null}>
                {busy === "comment" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
                Comment
              </Button>
            </div>
          </form>
        </div>
      </Panel>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start">
        {/* Main column: the service and its money */}
        <div className="min-w-0 space-y-6">
          {refund ? <RefundPanel request={request} /> : <ServiceDetails request={request} />}

          <RefundsPanel request={request} />

          <Panel title="Relationship">
            <dl className="grid gap-x-6 gap-y-5 sm:grid-cols-2">
              <Detail label="Relationship manager">
                {request.relationship_manager ? personName(request.relationship_manager) : null}
              </Detail>
              <Detail label="Referrer">{request.referrer ? personName(request.referrer) : null}</Detail>
            </dl>
            {request.payment_type === "credit" ? (
              <p className="mt-3 text-xs text-muted-foreground">Copied from the credit client when the request was submitted.</p>
            ) : null}
          </Panel>

          {refund ? null : (
          <Panel title="Pricing">
            <dl className="grid gap-4 sm:grid-cols-3">
              <div className="rounded-lg bg-muted/50 px-4 py-3">
                <dt className="text-xs text-muted-foreground">Selling price</dt>
                <dd className="mt-1 text-lg font-semibold tabular-nums text-foreground">
                  {inPricing(request.foreign_selling_price, request.selling_price)}
                </dd>
                {request.pricing_currency ? <dd className="text-xs tabular-nums text-muted-foreground">{naira(request.selling_price)}</dd> : null}
              </div>
              <div className="rounded-lg bg-muted/50 px-4 py-3">
                <dt className="text-xs text-muted-foreground">Cost price</dt>
                <dd className="mt-1 text-lg font-semibold tabular-nums text-foreground">
                  {inPricing(request.foreign_cost_price, request.cost_price)}
                </dd>
                {request.pricing_currency ? <dd className="text-xs tabular-nums text-muted-foreground">{naira(request.cost_price)}</dd> : null}
              </div>
              <div
                className={cn(
                  "rounded-lg px-4 py-3",
                  isNegative(request.revenue) ? "bg-[#dc2626]/[0.07]" : "bg-[#16a34a]/[0.08] dark:bg-[#16a34a]/15",
                )}
              >
                <dt className="text-xs text-muted-foreground">Revenue</dt>
                <dd
                  className={cn(
                    "mt-1 text-lg font-semibold tabular-nums",
                    isNegative(request.revenue) ? "text-destructive-text" : "text-success-text",
                  )}
                >
                  {inPricing(request.foreign_revenue, request.revenue)}
                </dd>
                {request.pricing_currency ? <dd className="text-xs tabular-nums text-muted-foreground">{naira(request.revenue)}</dd> : null}
              </div>
            </dl>
            {request.pricing_currency ? (
              <p className="mt-3 text-xs text-muted-foreground">
                Priced in {request.pricing_currency} at {rateText(request.pricing_rate, request.pricing_currency)}.
              </p>
            ) : null}
            <PersonPriceTable
              people={request.participant_prices}
              pricingCurrency={request.pricing_currency}
              discountCurrency={ticket?.discount_currency ?? ""}
              className="mt-5"
            />
            {request.participant_prices && request.participant_prices.length > 1 ? (
              <p className="mt-2 text-xs text-muted-foreground">The prices above are the totals of each person&apos;s.</p>
            ) : null}
            {ticket && ticket.published_fare !== null ? (
              <dl className="mt-5 grid gap-x-6 gap-y-4 border-t border-border pt-5 sm:grid-cols-2 xl:grid-cols-4">
                {ticket.discount_currency ? (
                  <Detail label="Discount currency">{rateText(ticket.discount_rate, ticket.discount_currency)}</Detail>
                ) : null}
                <Detail label="Published fare">{both(ticket.foreign_published_fare, ticket.discount_currency, ticket.published_fare)}</Detail>
                <Detail label="Net commission (after WHT)">
                  {both(ticket.foreign_net_commission, ticket.discount_currency, ticket.net_commission)}
                </Detail>
                <Detail label="Commission given to the customer">
                  {both(ticket.foreign_commission_given, ticket.discount_currency, ticket.commission_given)}
                </Detail>
                <Detail label="Balance commission">
                  {both(ticket.foreign_balance_commission, ticket.discount_currency, ticket.balance_commission)}
                </Detail>
              </dl>
            ) : null}
          </Panel>
          )}
        </div>

        {/* Rail: how it is paid */}
        <div className="min-w-0 space-y-6 lg:sticky lg:top-4">
          {refund ? (
            <Panel title="Documents">
              <div className="space-y-2">
                {fileButtons(refund.client_approval_files ?? [], "Client approval document", "approval")}
                {/* Refunds made before 2026-12-21 attached a supporting document instead. */}
                {fileButtons(evidenceFiles, refund.client_approval_files?.length ? "Payment evidence" : "Supporting document")}
                {!evidenceFiles.length ? (
                  <p className="text-sm text-muted-foreground">No payment evidence (optional for credit clients).</p>
                ) : null}
              </div>
              {refund.payout_status === "paid_out" ? (
                <div className="mt-3 space-y-2">
                  {fileButtons(
                    refund.payout_files?.length ? refund.payout_files : [{ file_name: refund.payout_name, content_type: "" }],
                    `Proof of payout · ${refund.paid_out_by?.full_name ?? ""}${refund.paid_out_at ? `, ${when(refund.paid_out_at)}` : ""}`,
                    "payout",
                    "green",
                  )}
                </div>
              ) : null}
              {refund.credit_restored ? (
                <p className="mt-3 rounded-md bg-[#16a34a]/[0.08] px-2.5 py-1.5 text-xs text-foreground">
                  Credit note applied: {refundAmount} came off what {request.client_name} owes.
                </p>
              ) : null}
            </Panel>
          ) : request.payment_type === "cash" ? (
            <Panel title="Payment">
              <p className="text-xs text-muted-foreground">Amount received</p>
              <p className="mt-1 text-2xl font-semibold tabular-nums text-foreground">
                {request.payment_currency && request.foreign_amount_paid !== null
                  ? formatMoney(request.foreign_amount_paid, request.payment_currency)
                  : naira(request.amount_paid)}
              </p>
              {request.payment_currency ? (
                <p className="mt-0.5 text-xs tabular-nums text-muted-foreground">
                  {naira(request.amount_paid)} at {rateText(request.payment_rate, request.payment_currency)}
                </p>
              ) : null}
              {request.payments.length ? <p className="mt-0.5 text-xs text-muted-foreground">At submission</p> : null}
              {request.payment_confirmation && wentThrough ? <PaymentCheckLine check={request.payment_confirmation} when={when} /> : null}
              {request.part_payment_reason ? (
                <div className="mt-3">
                  <p className="text-xs text-muted-foreground">Why it was part paid</p>
                  <p className="mt-0.5 text-sm text-foreground whitespace-pre-wrap break-words">{request.part_payment_reason}</p>
                </div>
              ) : null}
              {request.payments.length ? (
                <ol className="mt-4 space-y-2 border-t border-border pt-4">
                  {request.payments.map((payment) => (
                    <li key={payment.id} className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="text-sm font-medium tabular-nums text-foreground">
                          {payment.currency && payment.foreign_amount !== null
                            ? `${formatMoney(payment.foreign_amount, payment.currency)} · ${naira(payment.amount)}`
                            : naira(payment.amount)}
                        </p>
                        <p className="text-xs text-muted-foreground">
                          {payment.recorded_by.full_name} · {when(payment.created_at)}
                        </p>
                        <PaymentCheckLine check={payment.confirmation} when={when} />
                      </div>
                      <div className="flex shrink-0 flex-col items-end">
                        {(payment.evidence_files?.length
                          ? payment.evidence_files
                          : [{ file_name: payment.evidence_name, content_type: payment.evidence_type }]
                        ).map((file, index, all) => (
                          <Button
                            key={`${file.file_name}-${index}`}
                            variant="ghost"
                            size="sm"
                            onClick={() => openEvidence(payment.id, index + 1)}
                            disabled={busy === fileBusy(payment.id, index + 1)}
                            aria-label={
                              all.length > 1
                                ? `Open ${file.file_name}, proof ${index + 1} of ${all.length} of the payment of ${naira(payment.amount)}`
                                : `Open the proof of the payment of ${naira(payment.amount)}`
                            }
                            title={file.file_name}
                          >
                            {busy === fileBusy(payment.id, index + 1) ? (
                              <Loader2 className="size-4 animate-spin" />
                            ) : (
                              <ExternalLink className="size-4" />
                            )}
                            {all.length > 1 ? <span className="ml-1 text-xs tabular-nums">{index + 1}</span> : null}
                          </Button>
                        ))}
                      </div>
                    </li>
                  ))}
                </ol>
              ) : null}
              {owed ? (
                <p className="mt-3 rounded-md bg-amber-500/[0.1] px-2.5 py-1.5 text-xs text-foreground">
                  <span className="font-semibold">{request.payment_status === "not_paid" ? "Not paid" : "Still owed"}:</span>{" "}
                  {formatMoney(owed.amount, owed.currency)}
                  {request.pay_by ? (
                    <>
                      {" "}
                      · the client will pay by <span className="font-semibold">{formatPayBy(request.pay_by)}</span>
                      {payByState(request) === "overdue" ? (
                        <span className="ml-1.5 font-semibold text-destructive-text">(overdue)</span>
                      ) : payByState(request) === "due" ? (
                        <span className="ml-1.5 font-semibold">(due today)</span>
                      ) : null}
                    </>
                  ) : null}
                </p>
              ) : excess ? (
                <p className="mt-2 rounded-md bg-amber-500/[0.1] px-2.5 py-1.5 text-xs text-foreground">
                  <span className="font-semibold">Overpaid:</span> {formatMoney(excess.amount, excess.currency)} more than the selling
                  price.
                </p>
              ) : (
                <p className="mt-1 text-xs text-muted-foreground">Paid in full.</p>
              )}
              {evidenceFiles.length ? <div className="mt-4 space-y-2">{fileButtons(evidenceFiles, "Payment evidence")}</div> : null}
            </Panel>
          ) : credit ? (
            <Panel
              title="Credit"
              action={
                request.client_id ? (
                  <Link
                    href={`/service-requests/clients/${request.client_id}`}
                    className="text-xs text-[#0d47a1] hover:underline dark:text-[#38bdf8]"
                  >
                    Open the client
                  </Link>
                ) : null
              }
            >
              <p className="mb-4 text-xs text-muted-foreground">The client&apos;s credit when the request was submitted.</p>
              <CreditMeter
                currency={credit.currency}
                limit={Number(credit.credit_limit)}
                utilization={Number(credit.utilization)}
                requested={Number(credit.requested_amount)}
                compact
              />
            </Panel>
          ) : null}
        </div>
      </div>

      <Dialog open={reasonFor !== null} onOpenChange={(open) => !busy && !open && setReasonFor(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {reasonFor === "reject"
                ? request.held_change
                  ? "Reject this change"
                  : "Reject this request"
                : reasonFor === "change"
                  ? "Ask for changes"
                  : reasonFor === "void"
                    ? "Void this transaction"
                    : reasonFor === "edit"
                      ? "Ask to edit"
                      : reasonFor === "decline_edit"
                        ? "Decline the edit"
                        : reasonFor === "not_received"
                          ? "Payment not received"
                          : reasonFor === "recommend"
                            ? "Recommend this refund to the ED"
                            : reasonFor === "send_back"
                              ? request.held_change
                                ? "Send this change back"
                                : `Send this ${refund ? "refund" : "request"} back`
                              : "Cancel this request"}
            </DialogTitle>
            <DialogDescription>
              {reasonFor === "reject"
                ? request.held_change
                  ? "The change is dropped and the transaction stays as it was. The submitter is told why."
                  : "The submitter and everyone involved are told why. The client's balance does not change."
                : reasonFor === "change"
                  ? "The submitter is told what to change. Once they resubmit it, it comes back for review."
                  : reasonFor === "edit"
                    ? request.review_status === "reviewed"
                      ? `Say what needs to change and why. The head of Operations grants or declines it (the Tourism manager, for their own). A grant allows one round of changes, then it is reviewed again, and Tourism Accounts and everyone told about it hear of the change.`
                      : `Say what needs to change and why. The head of Operations grants or declines it (the Tourism manager, for their own). A grant allows one round of changes before it is reviewed.`
                  : reasonFor === "decline_edit"
                    ? "The submitter is told why. They can ask again."
                  : reasonFor === "not_received"
                    ? `Say why ${toCheckAmount} did not arrive. The payment stays in the history but no longer counts, so it is owed again. The submitter and the head of Operations are told.`
                  : reasonFor === "recommend"
                    ? `Say what you checked. The ED sees the refund of ${refundAmount} only now, with your comment, and approves or rejects it.`
                  : reasonFor === "send_back"
                    ? request.held_change
                      ? "The change is dropped and the transaction stays as it was. The submitter is told what to change and can make the change again."
                      : "The submitter is told what to change. Once they send it again, it starts again at the head of Operations' review."
                  : reasonFor === "void"
                    ? `Use this when the ${SERVICES[request.service].noun} was undone today, the day it was submitted, at no charge. It leaves the day's review and the totals.${request.payment_type === "credit" ? " The amount goes back to the client's balance." : ""} Everyone involved is told why. After today, a refund is the way back.`
                  : refund
                  ? "The submitter and everyone it reached are told why. Its share of what can be refunded is freed."
                  : request.payment_type === "credit" && request.status !== "pending_approval"
                  ? "Everyone involved is told why, and the amount goes back to the client's balance. You can start a new request from this one."
                  : "Everyone involved is told why. You can start a new request from this one."}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="reason">
              {reasonFor === "recommend" ? "Comment" : "Reason"}
            </Label>
            <Textarea
              id="reason"
              value={reason}
              maxLength={1000}
              rows={3}
              onChange={(event) => {
                setReason(event.target.value);
                setReasonError("");
              }}
              aria-invalid={Boolean(reasonError)}
            />
            {reasonError ? <p className="text-xs text-destructive-text">{reasonError}</p> : null}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setReasonFor(null)} disabled={busy !== null}>
              Go back
            </Button>
            <Button onClick={submitReason} disabled={busy !== null} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
              {reasonFor === "reject"
                ? request.held_change
                  ? "Reject change"
                  : "Reject request"
                : reasonFor === "change"
                  ? "Send back"
                  : reasonFor === "void"
                    ? "Void"
                    : reasonFor === "edit"
                      ? "Ask"
                      : reasonFor === "decline_edit"
                        ? "Decline"
                        : reasonFor === "not_received"
                          ? "Mark not received"
                          : reasonFor === "recommend"
                            ? "Recommend"
                            : reasonFor === "send_back"
                              ? "Send back"
                              : "Cancel request"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {allowed.pay_out && refund ? (
        <PayoutDialog
          request={request}
          amount={refundAmount}
          open={payingOut}
          onOpenChange={setPayingOut}
          onPaid={(updated) => {
            setRequest(updated);
            setPayingOut(false);
            setHistoryPage(1);
            setReloadKey((key) => key + 1);
            toast.success("Marked paid out. The submitter is told.");
          }}
        />
      ) : null}

      {allowed.add_payment ? (
        <AddPaymentDialog
          request={request}
          open={addingPayment}
          onOpenChange={setAddingPayment}
          onAdded={(updated) => {
            setRequest(updated);
            setAddingPayment(false);
            setHistoryPage(1);
            setReloadKey((key) => key + 1);
            toast.success("Payment added. It goes back for review.");
          }}
        />
      ) : null}

      <Dialog open={confirmApprove} onOpenChange={(open) => !busy && setConfirmApprove(open)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {stage === "review"
                ? "Send it for approval?"
                : stage === "first"
                  ? "Give the first approval?"
                  : "Give the final approval?"}
            </DialogTitle>
            <DialogDescription>
              {stage === "review"
                ? `The first approvers are then asked${refund ? ", then Internal Control and the ED" : ", then the ED"}.`
                : request.held_change
                ? request.approval_stage === "first"
                  ? "The change then goes to the ED for the final approval."
                  : `The change is then applied${
                      request.payment_type === "credit" ? " and the client's balance updated" : ""
                    }. Everyone involved is told.`
                : refund
                ? request.approval_stage === "first"
                  ? "Internal Control then checks it and recommends it to the ED, or sends it back."
                  : refund.method === "credit_note"
                    ? `${refundAmount} then comes off what ${request.client_name} owes, now. Everyone involved is told.`
                    : `Tourism Accounts is then asked to transfer ${refundAmount} to ${refund.account_name}. Everyone involved is told.`
                : request.approval_stage === "first"
                ? "The request then goes to the ED for the final approval. Everyone involved is told."
                : request.payment_type === "cash"
                  ? `The ${SERVICES[request.service].noun} can then go ahead, part paid. Later payments are added as they come in. Everyone involved is told.`
                  : `The ${SERVICES[request.service].noun} can then go ahead, and the amount is added to the client's credit utilization now. Everyone involved is told.`}
            </DialogDescription>
          </DialogHeader>
          <dl className="space-y-2 rounded-lg bg-muted/50 px-4 py-3 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">Request</dt>
              <dd>
                <CopyReference reference={request.reference} />
              </dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">{request.party_type === "affiliate" ? "Affiliate" : "Client"}</dt>
              <dd className="min-w-0 truncate text-right">{request.client_name}</dd>
            </div>
            {refund ? (
              <div className="flex justify-between gap-3 font-semibold">
                <dt>Amount to refund</dt>
                <dd className="tabular-nums">{refundAmount}</dd>
              </div>
            ) : credit ? (
              <>
                <div className="flex justify-between gap-3">
                  <dt className="text-muted-foreground">Amount</dt>
                  <dd className="tabular-nums">{formatMoney(credit.requested_amount, credit.currency)}</dd>
                </div>
                <div className="flex justify-between gap-3 font-semibold">
                  <dt>Balance after</dt>
                  <dd className={cn("tabular-nums", isNegative(credit.balance_after_request) && "text-destructive-text")}>
                    {formatMoney(credit.balance_after_request, credit.currency)}
                  </dd>
                </div>
              </>
            ) : (
              <div className="flex justify-between gap-3">
                <dt className="text-muted-foreground">Selling price</dt>
                <dd className="tabular-nums">{naira(request.selling_price)}</dd>
              </div>
            )}
          </dl>
          <div className="space-y-1.5">
            <Label htmlFor="approve-comment">Comment (optional)</Label>
            <Textarea
              id="approve-comment"
              value={approveComment}
              maxLength={1000}
              rows={2}
              onChange={(event) => setApproveComment(event.target.value)}
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmApprove(false)} disabled={busy !== null}>
              Go back
            </Button>
            <Button
              onClick={async () => {
                const done =
                  stage === "review" ? "Sent for approval." : stage === "first" ? "First approval given." : "Request approved.";
                if (await act("approve", () => approveRequest(request.id, approveComment.trim()), done))
                  setConfirmApprove(false);
              }}
              disabled={busy !== null}
              className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
            >
              {busy === "approve" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <ShieldCheck className="mr-1.5 size-4" />}
              {approveLabel}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

    </div>
  );
}
