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
  Lock,
  MessageSquare,
  Pencil,
  RotateCcw,
  Send,
  ShieldCheck,
  ShieldX,
  X,
  Undo2,
  Eraser,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";

import { personName } from "@/components/clients/staff-picker";
import { CreditMeter } from "@/components/service-requests/wizard/credit-meter";
import { RequestStatusBadge, ReviewBadge } from "@/components/service-requests/status-badge";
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
  cancelRequest,
  evidenceLink,
  fetchRequest,
  fetchRequestHistory,
  rejectRequest,
  requestChange,
  MAX_COMMENT,
  reviewRequest,
  SERVICES,
  voidRequest,
  type PackageComponent,
  type RequestEvent,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";
import { hasNextPage } from "@/lib/api/types";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

const EVENT_TEXT: Record<RequestEvent["action"], string> = {
  submitted: "submitted the request",
  sent_for_approval: "submitted it; it went for approval",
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
};
const EVENT_ICON: Record<RequestEvent["action"], typeof Send> = {
  submitted: Send,
  sent_for_approval: Send,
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
};

function when(iso: string) {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function day(date: string) {
  return new Date(`${date}T00:00:00`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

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
  const decided = (stage: "first" | "final") => request.decisions.find((d) => d.stage === stage);
  const submitted = find("submitted") ?? find("sent_for_approval");
  const list: Stage[] = [
    { label: "Submitted", state: "done", who: request.submitted_by.full_name, at: submitted?.created_at ?? request.created_at },
  ];
  const wentForApproval = Boolean(find("sent_for_approval")) || request.decisions.length > 0 || request.status === "pending_approval";
  const stopped = request.status === "rejected" || request.status === "cancelled" || request.status === "voided";

  if (wentForApproval) {
    for (const [stage, label] of [
      ["first", "First approval"],
      ["final", "ED's approval"],
    ] as const) {
      const decision = decided(stage);
      if (decision?.decision === "approved") {
        list.push({ label, state: "done", who: decision.decided_by.full_name, at: decision.created_at });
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
    if (request.review_status === "reviewed") {
      list.push({ label: "Reviewed", state: "done", who: request.reviewed_by?.full_name, at: request.reviewed_at ?? undefined });
    } else if (request.review_status === "changes_requested") {
      list.push({ label: "Changes requested", state: "current" });
    } else {
      list.push({ label: "Review", state: request.review_status === "awaiting" ? "current" : "todo" });
    }
    list.push({ label: "Day closed", state: request.day_closed ? "done" : "todo" });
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
            <span className="min-w-0 sm:pr-4">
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
                <span className="block truncate text-xs text-muted-foreground">
                  {[item.who, item.at ? when(item.at) : null].filter(Boolean).join(" · ")}
                </span>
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
      ["Route", t("route")],
      ["Travel", dates("departure_date", "return_date")],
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
                      {value}
                    </Detail>
                  ))}
                </dl>
              </li>
            );
          })}
        </ol>
      </Panel>
    </>
  );
}

/** The service's own details: the ticket, the visa, the hotel stay or the service. */
function ServiceDetails({ request }: { request: ServiceRequestDetail }) {
  const party = <Detail label={request.party_type === "affiliate" ? "Affiliate" : "Client"}>{request.client_name}</Detail>;
  const big = "text-2xl font-semibold tracking-tight text-foreground";
  if (request.ticket) {
    const ticket = request.ticket;
    const stops = ticket.route.split("-");
    return (
      <Panel title="Ticket">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2" aria-label={`Route ${ticket.route}`}>
          {stops.map((stop, index) => (
            <Fragment key={`${stop}-${index}`}>
              <span className="font-mono text-2xl font-semibold tracking-wide text-foreground">{stop}</span>
              {index < stops.length - 1 ? <ArrowRight className="size-4 text-muted-foreground" aria-hidden="true" /> : null}
            </Fragment>
          ))}
        </div>
        <p className="mt-1 text-sm text-muted-foreground">
          {day(ticket.departure_date)}
          {ticket.return_date ? ` – ${day(ticket.return_date)}` : " · one way"}
        </p>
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
      </Panel>
    );
  }
  return null;
}

type ReasonAction = "reject" | "cancel" | "change" | "void";

export default function RequestDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [request, setRequest] = useState<ServiceRequestDetail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [reasonFor, setReasonFor] = useState<ReasonAction | null>(null);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState("");
  const [confirmApprove, setConfirmApprove] = useState(false);
  const [history, setHistory] = useState<RequestEvent[]>([]);
  const [historyPage, setHistoryPage] = useState(1);
  const [historyMore, setHistoryMore] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const [comment, setComment] = useState("");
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
      setReasonError("Give a reason.");
      return;
    }
    const ok =
      reasonFor === "reject"
        ? await act("reject", () => rejectRequest(request.id, reason.trim()), "Request rejected.")
        : reasonFor === "change"
          ? await act("change", () => requestChange(request.id, reason.trim()), "Sent back to the submitter for changes.")
          : reasonFor === "void"
            ? await act("void", () => voidRequest(request.id, reason.trim()), "Transaction voided.")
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
      const added = await addComment(request.id, text);
      // Newest first, as the history is listed.
      setHistory((current) => [added, ...current]);
      setComment("");
    } catch (err) {
      setCommentError(extractApiErrorMessage(err, "The comment was not saved. Try again."));
    } finally {
      setBusy(null);
    }
  }

  async function openEvidence() {
    if (!request) return;
    setBusy("evidence");
    try {
      window.open(await evidenceLink(request.id), "_blank", "noopener");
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
  const closed = request.status === "cancelled" || request.status === "rejected" || request.status === "voided";
  const excess = request.excess_received;
  const EvidenceIcon = request.evidence?.content_type === "application/pdf" ? FileText : ImageIcon;
  const reopening = request.review_status === "reviewed";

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
            <span className="font-mono text-sm text-muted-foreground">{request.reference}</span>
            <RequestStatusBadge status={request.status} stage={request.approval_stage} />
            <ReviewBadge status={request.review_status} />
            <Badge variant="secondary">{request.payment_type === "cash" ? "Cash" : "Credit"}</Badge>
            {request.party_type === "affiliate" ? <Badge variant="secondary">Affiliate</Badge> : null}
            {excess ? <Badge variant="warning">Overpaid</Badge> : null}
          </div>
          <h1 className="mt-2 text-xl font-bold tracking-tight text-foreground text-balance break-words sm:text-2xl">
            {request.title}
          </h1>
        </div>
        <div className="flex flex-wrap gap-2 shrink-0">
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
              {reopening ? "Reopen for changes" : "Ask for changes"}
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

      {pending ? (
        <div className="flex flex-col gap-4 rounded-xl border border-amber-500/40 bg-amber-500/[0.07] p-5 md:flex-row md:items-center md:justify-between">
          <div>
            <p className="font-semibold text-foreground">
              {request.approval_stage === "first" ? "Waiting for the first approval" : "Waiting for the ED's final approval"}
            </p>
            <p className="mt-1 text-sm text-foreground/80">
              {request.approval_stage === "first"
                ? "The Sales supervisor, the Operations supervisor or the Tourism manager approves first, then the ED."
                : "The first approval is given. The ED approves last; the client's balance changes then."}
              {allowed.approve ? "" : ` The ${SERVICES[request.service].noun} is not started until then.`}
            </p>
          </div>
          {allowed.approve ? (
            <div className="flex gap-2 shrink-0">
              <Button variant="outline" onClick={() => setReasonFor("reject")} disabled={busy !== null}>
                <ShieldX className="mr-1.5 size-4" />
                Reject
              </Button>
              <Button
                onClick={() => setConfirmApprove(true)}
                disabled={busy !== null}
                className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
              >
                <ShieldCheck className="mr-1.5 size-4" />
                {request.approval_stage === "first" ? "Give first approval" : "Give final approval"}
              </Button>
            </div>
          ) : null}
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

      {request.day_closed ? (
        <div className="flex items-start gap-3 rounded-xl border border-border bg-muted/40 p-4 text-sm text-foreground">
          <Lock className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <p>
            Tourism Accounts has closed this day, so the transaction can no longer change. A correction is made with a new,
            linked transaction.
          </p>
        </div>
      ) : null}

      {closed && request.closed_reason ? (
        <div className="rounded-xl border border-[#dc2626]/25 bg-[#dc2626]/[0.05] p-5">
          <p className="text-sm font-semibold text-foreground">{request.status === "rejected" ? "Why it was rejected" : request.status === "voided" ? "Why it was voided" : "Why it was cancelled"}</p>
          <p className="mt-1 text-sm text-foreground whitespace-pre-wrap">{request.closed_reason}</p>
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start">
        {/* Main column: the service and its money */}
        <div className="min-w-0 space-y-6">
          <ServiceDetails request={request} />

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
        </div>

        {/* Rail: how it is paid, then what happened */}
        <div className="min-w-0 space-y-6 lg:sticky lg:top-4">
          {request.payment_type === "cash" ? (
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
              {excess ? (
                <p className="mt-2 rounded-md bg-amber-500/[0.1] px-2.5 py-1.5 text-xs text-foreground">
                  <span className="font-semibold">Overpaid:</span> {formatMoney(excess.amount, excess.currency)} more than the selling
                  price.
                </p>
              ) : (
                <p className="mt-1 text-xs text-muted-foreground">Paid in full.</p>
              )}
              {request.evidence ? (
                <button
                  type="button"
                  onClick={openEvidence}
                  disabled={busy === "evidence"}
                  className="mt-4 flex w-full items-center gap-3 rounded-lg border border-border px-3 py-2.5 text-left transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]">
                    {busy === "evidence" ? <Loader2 className="size-4 animate-spin" /> : <EvidenceIcon className="size-4" aria-hidden="true" />}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-xs text-muted-foreground">Payment evidence</span>
                    <span className="block truncate text-sm font-medium text-foreground">{request.evidence.file_name}</span>
                  </span>
                  <ExternalLink className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                </button>
              ) : null}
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

          <Panel title="Activity">
            <form onSubmit={submitComment} className="mb-5 space-y-2">
              <Label htmlFor="comment" className="sr-only">
                Add a comment
              </Label>
              <Textarea
                id="comment"
                value={comment}
                maxLength={MAX_COMMENT}
                rows={2}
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
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs text-muted-foreground">The submitter and earlier commenters are told.</p>
                <Button type="submit" size="sm" variant="outline" disabled={busy !== null}>
                  {busy === "comment" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
                  Comment
                </Button>
              </div>
            </form>
            {historyLoading && history.length === 0 ? (
              <div className="space-y-3">
                <Skeleton className="h-10" />
                <Skeleton className="h-10" />
              </div>
            ) : (
              <ol className="relative space-y-4 before:absolute before:left-3.5 before:top-2 before:bottom-2 before:w-px before:bg-border">
                {history.map((event) => {
                  const Icon = EVENT_ICON[event.action];
                  return (
                    <li key={event.id} className="relative flex gap-3">
                      <span className="relative flex size-7 shrink-0 items-center justify-center rounded-full border border-border bg-card text-muted-foreground">
                        <Icon className="size-3.5" aria-hidden="true" />
                      </span>
                      <div className="min-w-0 pt-0.5">
                        <p className="text-sm text-foreground">
                          <span className="font-medium">{event.actor?.full_name ?? "Someone"}</span>{" "}
                          {EVENT_TEXT[event.action]}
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
            )}
            {historyMore ? (
              <Button
                variant="ghost"
                size="sm"
                className="mt-4"
                disabled={historyLoading}
                onClick={() => setHistoryPage((current) => current + 1)}
              >
                {historyLoading ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
                Show older entries
              </Button>
            ) : null}
          </Panel>
        </div>
      </div>

      <Dialog open={reasonFor !== null} onOpenChange={(open) => !busy && !open && setReasonFor(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {reasonFor === "reject"
                ? "Reject this request"
                : reasonFor === "change"
                  ? reopening
                    ? "Reopen for changes"
                    : "Ask for changes"
                  : reasonFor === "void"
                    ? "Void this transaction"
                    : "Cancel this request"}
            </DialogTitle>
            <DialogDescription>
              {reasonFor === "reject"
                ? "The submitter and everyone involved are told why. The client's balance does not change."
                : reasonFor === "change"
                  ? reopening
                    ? "It was reviewed: the submitter is told what to change, and Tourism Accounts is told it is reopened. The day cannot be closed until it is reviewed again."
                    : "The submitter is told what to change. Once they resubmit it, it comes back for review."
                  : reasonFor === "void"
                    ? `Use this when the ${SERVICES[request.service].noun} was undone today, the day it was submitted, at no charge. It leaves the day's review and the totals.${request.payment_type === "credit" ? " The amount goes back to the client's balance." : ""} Everyone involved is told why. After today, a refund is the way back.`
                  : request.payment_type === "credit" && request.status !== "pending_approval"
                  ? "Everyone involved is told why, and the amount goes back to the client's balance. You can start a new request from this one."
                  : "Everyone involved is told why. You can start a new request from this one."}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="reason">Reason</Label>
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
              {reasonFor === "reject" ? "Reject request" : reasonFor === "change" ? "Send back" : reasonFor === "void" ? "Void" : "Cancel request"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={confirmApprove} onOpenChange={(open) => !busy && setConfirmApprove(open)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{request.approval_stage === "first" ? "Give the first approval?" : "Give the final approval?"}</DialogTitle>
            <DialogDescription>
              {request.approval_stage === "first"
                ? "The request then goes to the ED for the final approval. Everyone involved is told."
                : `The ${SERVICES[request.service].noun} can then go ahead, and the amount is added to the client's credit utilization now. Everyone involved is told.`}
            </DialogDescription>
          </DialogHeader>
          <dl className="space-y-2 rounded-lg bg-muted/50 px-4 py-3 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">Request</dt>
              <dd className="font-mono">{request.reference}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">{request.party_type === "affiliate" ? "Affiliate" : "Client"}</dt>
              <dd className="min-w-0 truncate text-right">{request.client_name}</dd>
            </div>
            {credit ? (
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
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmApprove(false)} disabled={busy !== null}>
              Go back
            </Button>
            <Button
              onClick={async () => {
                const done = request.approval_stage === "first" ? "First approval given." : "Request approved.";
                if (await act("approve", () => approveRequest(request.id), done)) setConfirmApprove(false);
              }}
              disabled={busy !== null}
              className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
            >
              {busy === "approve" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <ShieldCheck className="mr-1.5 size-4" />}
              {request.approval_stage === "first" ? "Give first approval" : "Give final approval"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

    </div>
  );
}
