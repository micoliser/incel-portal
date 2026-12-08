"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import axios from "axios";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Banknote,
  BedDouble,
  Briefcase,
  FileCheck2,
  Luggage,
  Plane,
  Sparkles,
  Check,
  Loader2,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";

import { StaffPicker, personName } from "@/components/clients/staff-picker";
import { CreditClientPicker } from "@/components/service-requests/credit-client-picker";
import { SuggestInput } from "@/components/service-requests/suggest-input";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { fieldErrors, formatMoney } from "@/lib/api/clients";
import {
  amountOrNull,
  parseAmount,
  SERVICES,
  checkRequest,
  checkResubmit,
  resubmitRequest,
  submitRequest,
  uploadEvidence,
  type Evidence,
  type ServiceRequestDetail,
  type RequestPayload,
} from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

import { CreditMeter } from "./credit-meter";
import { CurrencyFields } from "./currency-fields";
import { Computed, Field, Group, Segmented, Toggle } from "./parts";
import { EvidenceDrop, type AttachedEvidence } from "./evidence-drop";
import { PackageComponents } from "./package-components";
import {
  COMPONENT_LABEL,
  FIELD_STEP,
  PEOPLE,
  SERVICE_CHOICES,
  STEPS,
  checkStep,
  currencyOf,
  figures,
  followDiscount,
  inCurrency,
  negativeRevenue,
  packageParts,
  stepsFor,
  toNaira,
  withPrefills,
  zeroRevenue,
  type Errors,
  type Fx,
  type StepId,
  type TicketValues,
} from "./model";
import { Stepper } from "./stepper";
import { SummaryRail } from "./summary-rail";

const naira = (value: number | null) => (value === null ? "—" : formatMoney(value, "NGN"));
const stepIndex = (step: StepId) => STEPS.findIndex((s) => s.id === step);
const day = (date: string) => new Date(`${date}T00:00:00`).toLocaleDateString("en-GB", { dateStyle: "medium" });

// The wizard -----------------------------------------------------------------

type Props = {
  initial: TicketValues;
  /** The cancelled or rejected request this copies, if any. Copies open on the review step. */
  createdFrom: string | null;
  /** Whether the service was already chosen (a link with ?service=, or a copy): it is then shown as selected. */
  serviceChosen?: boolean;
  /** The services this person may submit; the service step offers only these (all when unknown). */
  allowedServices?: string[];
  /** The request being changed after the reviewer asked for changes. Its service, cash or credit and credit client stay. */
  editing?: string | null;
  onSubmitted: (request: ServiceRequestDetail) => void;
};

/** Steps that cannot be changed when editing a submitted request. */
const LOCKED_WHEN_EDITING: StepId[] = ["service", "payment"];

const SERVICE_ICONS = { ticket: Plane, visa: FileCheck2, hotel: BedDouble, other_service: Sparkles, travel_package: Luggage } as const;
// Package fields that components are filled in from.
const PACKAGE_SOURCES = new Set(["travellers", "travel_start", "travel_end", "primary_vendor"]);

/** Every field message from a 400, with a package's component problems as `components.<n>.<field>`. */
function serverErrors(error: unknown): Errors {
  const flat: Errors = { ...fieldErrors(error) };
  const details = axios.isAxiosError(error)
    ? (error.response?.data as { error?: { details?: Record<string, unknown> } } | undefined)?.error?.details
    : undefined;
  const components = details?.components;
  if (components && typeof components === "object" && !Array.isArray(components)) {
    delete flat.components;
    for (const [index, problems] of Object.entries(components as Record<string, Record<string, unknown>>)) {
      for (const [field, value] of Object.entries(problems ?? {})) {
        const message = Array.isArray(value) ? value.find((item) => typeof item === "string") : value;
        if (typeof message === "string") flat[`components.${index}.${field}`] = message;
      }
    }
  }
  return flat;
}

/** An amount typed in another currency, with its Naira amount: "USD 100.00 (₦150,000.00)". */
function withNaira(amount: number | null, fx: Fx): string {
  if (amount === null) return "—";
  if (!fx) return naira(amount);
  return `${inCurrency(amount, fx)} (${naira(toNaira(amount, fx))})`;
}

/** The currency a field is typed in, for its label: "₦" or "USD". */
const symbol = (fx: Fx) => (fx ? fx.currency || "other currency" : "₦");

/** "USD at ₦1,500" */
function rateText(fx: Fx): string {
  if (!fx) return "Naira";
  return `${fx.currency || "—"} at ${fx.rate === null ? "—" : `₦${fx.rate.toLocaleString("en-NG", { maximumFractionDigits: 6 })}`}`;
}

/** The Naira amount under a field typed in another currency. */
function nairaHint(amount: number | null, fx: Fx): string | undefined {
  if (!fx) return undefined;
  const value = toNaira(amount, fx);
  return value === null ? `In Naira at the ${currencyOf(fx)} rate.` : `= ${naira(value)}`;
}

export function newToken() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  // Older browsers and plain-http hosts: a v4-shaped id from getRandomValues.
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export function TicketWizard({ initial, createdFrom, serviceChosen = false, allowedServices, editing = null, onSubmitted }: Props) {
  const opened = Boolean(createdFrom || editing);
  const [values, setValues] = useState<TicketValues>(initial);
  const [chosen, setChosen] = useState(serviceChosen || opened);
  const [step, setStep] = useState<StepId>(opened ? "review" : "service");
  const [reached, setReached] = useState(opened ? STEPS.length - 1 : 0);
  const [errors, setErrors] = useState<Errors>({});
  const [submitting, setSubmitting] = useState(false);
  const [submitStage, setSubmitStage] = useState<"checking" | "uploading" | "saving">("checking");
  const [serverError, setServerError] = useState("");
  const [pickingClient, setPickingClient] = useState(!initial.client);
  const submitted = useRef(false);
  // One per form, sent with every attempt, so a retry after a lost response
  // gets back the request already made instead of making (and charging) another.
  const clientToken = useRef<string>(newToken());
  const heading = useRef<HTMLHeadingElement | null>(null);
  const top = useRef<HTMLDivElement | null>(null);
  const f = figures(values);
  const attached: AttachedEvidence = values.evidence_file
    ? { name: values.evidence_file.name, type: values.evidence_file.type, size: values.evidence_file.size, kept: false }
    : values.evidence
      ? { name: values.evidence.file_name, type: values.evidence.content_type, size: values.evidence.size, kept: true }
      : null;

  const set = useCallback(<K extends keyof TicketValues>(field: K, value: TicketValues[K]) => {
    setValues((current) => {
      const next = followDiscount({ ...current, [field]: value }, field);
      // A package's components follow its travellers, dates and primary vendor until changed there.
      if (PACKAGE_SOURCES.has(field as string)) {
        next.components = next.components.map((component) => withPrefills(component, next));
      }
      return next;
    });
    setErrors((current) => {
      const key =
        field === "client" || field === "relationship_manager" || field === "referrer"
          ? field === "client"
            ? "client_id"
            : `${field}_id`
          : (field as string);
      if (!current[key]) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
  }, []);

  // Steps are history entries, so the browser's Back button goes back a step.
  const go = useCallback((next: StepId, push = true) => {
    setStep(next);
    setErrors({});
    setReached((current) => Math.max(current, stepIndex(next)));
    // Next.js keeps its own router state in history entries; add the step to it, never replace it.
    if (push) {
      window.history.pushState({ ...window.history.state, ticketStep: next }, "", `${window.location.pathname}${window.location.search}`);
    }
    window.requestAnimationFrame(() => {
      top.current?.scrollIntoView({ block: "start", behavior: "smooth" });
      heading.current?.focus({ preventScroll: true });
    });
  }, []);

  useEffect(() => {
    window.history.replaceState({ ...window.history.state, ticketStep: step }, "", window.location.href);
    const onPop = (event: PopStateEvent) => {
      const target = (event.state as { ticketStep?: StepId } | null)?.ticketStep;
      if (target) go(target, false);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
    // Only once: the first entry is the step the wizard opened on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Leaving with a half-filled request asks first.
  useEffect(() => {
    const dirty = (event: BeforeUnloadEvent) => {
      if (submitted.current || stepIndex(step) === 0) return;
      event.preventDefault();
    };
    window.addEventListener("beforeunload", dirty);
    return () => window.removeEventListener("beforeunload", dirty);
  }, [step]);

  function next() {
    const problems = checkStep(step, values);
    if (Object.keys(problems).length) {
      setErrors(problems);
      window.requestAnimationFrame(() => document.querySelector<HTMLElement>("[aria-invalid='true']")?.focus());
      return;
    }
    go(STEPS[stepIndex(step) + 1].id);
  }

  function back() {
    if (stepIndex(step) > 0) window.history.back();
  }

  function payload(evidence: Evidence | null): RequestPayload {
    const credit = values.payment_type === "credit" && values.client;
    // A credit request takes its client's people, so only a cash form sends them.
    const people = credit
      ? {}
      : { relationship_manager_id: values.relationship_manager?.id ?? null, referrer_id: values.referrer?.id ?? null };
    const names = (list: string[]) => list.map((name) => name.trim()).filter(Boolean);
    const money = (value: string) => amountOrNull(value);
    // A section's currency and rate as sent: "" and null for Naira; a shared currency sends the rate it shares.
    const fxFields = (fx: Fx, rate: string) => ({
      currency: fx ? fx.currency : "",
      rate: fx ? (fx.locked ? (fx.rate === null ? null : String(fx.rate)) : money(rate)) : null,
    });
    const pricing = fxFields(f.pricingFx, values.pricing_rate);
    const parts = values.service === "travel_package" ? packageParts(values, f.pricingFx) : [];
    const component = (c: (typeof values.components)[number], index: number): Record<string, unknown> => {
      const common = {
        kind: c.kind,
        vendor: c.vendor.trim(),
        selling_price: money(c.selling_price) ?? "",
        cost_price: c.kind === "ticket" && c.discount ? null : money(c.cost_price),
      };
      if (c.kind === "visa") return { ...common, applicants: names(c.applicants), country: c.country.trim(), visa_type: c.visa_type.trim() };
      if (c.kind === "hotel") {
        return {
          ...common,
          guests: names(c.guests),
          check_in: c.check_in,
          check_out: c.check_out,
          hotel_name: c.hotel_name.trim(),
          location: c.location.trim(),
          room_type: c.room_type.trim(),
        };
      }
      if (c.kind === "other_service") {
        return {
          ...common,
          service_type: c.service_type.trim(),
          provider: c.provider.trim(),
          service_date: c.service_date,
          duration: c.duration.trim(),
        };
      }
      return {
        ...common,
        passengers: names(c.passengers),
        airline: c.airline.trim(),
        pnr: c.pnr.replace(/\s/g, "").toUpperCase(),
        departure_date: c.departure_date,
        return_date: c.return_date || null,
        route: c.route.replace(/\s/g, "").toUpperCase(),
        published_fare: c.discount ? money(c.published_fare) : null,
        net_commission: c.discount ? money(c.net_commission) : null,
        commission_given: c.discount ? money(c.commission_given) : null,
        discount_currency: fxFields(parts[index]?.discountFx ?? null, c.discount_rate).currency,
        discount_rate: fxFields(parts[index]?.discountFx ?? null, c.discount_rate).rate,
      };
    };
    const cash = values.payment_type === "cash";
    const payment = fxFields(f.paymentFx, values.payment_rate);
    const paid = {
      amount_paid: cash ? money(values.amount_paid) : null,
      payment_currency: cash && !f.nothingPaid ? payment.currency : "",
      payment_rate: cash && !f.nothingPaid ? payment.rate : null,
      part_payment_reason: cash && f.partPaid ? values.part_payment_reason.trim() : "",
    };
    if (values.service === "travel_package") {
      return {
        payment_type: values.payment_type ?? "cash",
        client_id: credit ? values.client!.id : null,
        client_name: credit ? undefined : values.client_name.trim(),
        ...people,
        travellers: names(values.travellers),
        travel_start: values.travel_start,
        travel_end: values.travel_end || null,
        package_name: values.package_name.trim(),
        primary_vendor: values.primary_vendor.trim(),
        components: values.components.map(component),
        confirm_zero_revenue: values.confirm_zero_revenue,
        pricing_currency: pricing.currency,
        pricing_rate: pricing.rate,
        ...paid,
        evidence: values.payment_type === "cash" ? evidence : null,
        created_from: editing ? null : createdFrom,
        client_token: clientToken.current,
      };
    }
    const details: Partial<RequestPayload> =
      values.service === "visa"
        ? { applicants: names(values.applicants), country: values.country.trim(), visa_type: values.visa_type.trim() }
        : values.service === "hotel"
          ? {
              guests: names(values.guests),
              check_in: values.check_in,
              check_out: values.check_out,
              hotel_name: values.hotel_name.trim(),
              location: values.location.trim(),
              room_type: values.room_type.trim(),
            }
          : values.service === "other_service"
            ? {
                service_type: values.service_type.trim(),
                provider: values.provider.trim(),
                service_date: values.service_date,
                duration: values.duration.trim(),
              }
            : {
                party_type: values.party_type,
                passengers: names(values.passengers),
                airline: values.airline.trim(),
                pnr: values.pnr.replace(/\s/g, "").toUpperCase(),
                departure_date: values.departure_date,
                return_date: values.return_date || null,
                route: values.route.replace(/\s/g, "").toUpperCase(),
              };
    return {
      payment_type: values.payment_type ?? "cash",
      client_id: credit ? values.client!.id : null,
      client_name: credit ? undefined : values.client_name.trim(),
      ...people,
      ...details,
      vendor: values.vendor.trim(),
      published_fare: f.discountUsed ? amountOrNull(values.published_fare) : null,
      net_commission: f.discountUsed ? amountOrNull(values.net_commission) : null,
      commission_given: f.discountUsed ? amountOrNull(values.commission_given) : null,
      ...(values.service === "ticket"
        ? {
            discount_currency: fxFields(f.discountFx, values.discount_rate).currency,
            discount_rate: fxFields(f.discountFx, values.discount_rate).rate,
          }
        : {}),
      selling_price: amountOrNull(values.selling_price) ?? "",
      cost_price: f.discountUsed ? null : amountOrNull(values.cost_price),
      confirm_zero_revenue: values.confirm_zero_revenue,
      pricing_currency: pricing.currency,
      pricing_rate: pricing.rate,
      ...paid,
      evidence: values.payment_type === "cash" ? evidence : null,
      created_from: editing ? null : createdFrom,
      client_token: clientToken.current,
    };
  }

  async function submit() {
    // Every step is checked again, in case something was skipped by jumping around.
    for (const s of STEPS) {
      const problems = checkStep(s.id, values);
      if (Object.keys(problems).length) {
        go(s.id);
        setErrors(problems);
        return;
      }
    }
    setSubmitting(true);
    setServerError("");
    try {
      // Nothing received: no evidence is sent or uploaded.
      const cash = values.payment_type === "cash" && !f.nothingPaid;
      const file = cash ? values.evidence_file : null;
      // 1. Check the whole request first. A file is only described, not sent,
      //    so a request with mistakes never puts anything in storage.
      const described: Evidence | null = file
        ? { object_key: "", file_name: file.name, content_type: file.type, size: file.size }
        : values.evidence;
      const checked = editing
        ? await checkResubmit(editing, payload(cash ? described : null))
        : await checkRequest(values.service, payload(cash ? described : null));
      if ("id" in checked) {
        // Already submitted by an earlier attempt whose response never arrived.
        submitted.current = true;
        onSubmitted(checked);
        return;
      }
      // 2. Only now upload the chosen file, and keep the result so a retry does not upload it again.
      let evidence = values.evidence;
      if (file) {
        setSubmitStage("uploading");
        evidence = await uploadEvidence(file);
        setValues((current) => ({ ...current, evidence, evidence_file: null }));
      }
      // 3. Save the request.
      setSubmitStage("saving");
      const created = editing
        ? await resubmitRequest(editing, payload(cash ? evidence : null))
        : await submitRequest(values.service, payload(cash ? evidence : null));
      submitted.current = true;
      onSubmitted(created);
    } catch (error) {
      const byField = serverErrors(error);
      const fields = Object.keys(byField);
      if (fields.length) {
        // Send them to the first step with a problem, with every message on it.
        const stepOf = (field: string): StepId | undefined => {
          if (field.startsWith("components.")) return "pricing";
          // A package's currency and rate are set on its own step.
          if (values.service === "travel_package" && (field === "pricing_currency" || field === "pricing_rate")) return "details";
          return FIELD_STEP[field];
        };
        const first = STEPS.find((s) => fields.some((field) => stepOf(field) === s.id))?.id ?? "review";
        go(first);
        setErrors(byField);
        setServerError(
          editing
            ? "The changes were not saved. Correct the fields marked in red and continue."
            : "The request was not submitted. Correct the fields marked in red and continue.",
        );
      } else {
        setServerError(
          error instanceof Error && !("isAxiosError" in error)
            ? error.message
            : extractApiErrorMessage(error, editing ? "The changes could not be saved. Try again." : "The request could not be submitted. Try again."),
        );
      }
    } finally {
      setSubmitting(false);
      setSubmitStage("checking");
    }
  }

  /** The selling price the amount received must cover, in the payment's currency when it is the pricing's, else in Naira. */
  const paidHint = () => {
    const samePricing = currencyOf(f.paymentFx) === currencyOf(f.pricingFx);
    const target = samePricing ? inCurrency(f.selling, f.pricingFx) : naira(f.sellingNaira);
    const converted = f.paymentFx && f.paidNaira !== null ? `${naira(f.paidNaira)}. ` : "";
    if (f.selling === null) return converted ? `= ${converted.trim()}` : undefined;
    return `${converted ? `= ${converted}` : ""}The selling price is ${target}${samePricing ? "" : " in Naira"}. Less, or 0 if nothing has been paid yet, is a part payment.`;
  };
  const err = (field: string) => errors[field];
  const invalid = (field: string) => ({
    "aria-invalid": Boolean(errors[field]),
    "aria-describedby": errors[field] ? `ticket-${field}-error` : undefined,
    className: cn(errors[field] && "border-destructive"),
  });
  const text = (field: keyof TicketValues, props: React.ComponentProps<typeof Input> = {}) => (
    <Input
      id={`ticket-${field}`}
      value={values[field] as string}
      onChange={(event) => set(field, event.target.value as never)}
      {...invalid(field)}
      {...props}
      className={cn(invalid(field).className, props.className)}
    />
  );
  const suggest = (field: "country" | "visa_type" | "vendor" | "hotel_name" | "location" | "service_type" | "provider", max: number) => (
    <SuggestInput
      id={`ticket-${field}`}
      service={values.service}
      field={field}
      value={values[field]}
      onValueChange={(value) => set(field, value)}
      maxLength={max}
      {...invalid(field)}
    />
  );
  const list = (names: string[]) => names.map((p) => p.trim()).filter(Boolean).join(", ");
  const detailRows = (): Array<[string, string]> => {
    if (values.service === "travel_package") {
      return [
        ["Travellers", list(values.travellers)],
        ["Total travellers", String(values.travellers.filter((name) => name.trim()).length)],
        ["Travel dates", [values.travel_start, values.travel_end].filter(Boolean).map(day).join(" to ")],
        ["Package", values.package_name],
        ["Primary vendor", values.primary_vendor],
      ];
    }
    if (values.service === "visa") {
      return [
        ["Applicants", list(values.applicants)],
        ["Visa country", values.country],
        ["Visa type", values.visa_type],
        ["Vendor", values.vendor],
      ];
    }
    if (values.service === "hotel") {
      return [
        ["Guests", list(values.guests)],
        ["Hotel", values.hotel_name],
        ["Location", values.location],
        ...(values.room_type ? ([["Room type", values.room_type]] as Array<[string, string]>) : []),
        ["Stay", [values.check_in, values.check_out].filter(Boolean).map(day).join(" to ")],
        ["Vendor", values.vendor],
      ];
    }
    if (values.service === "other_service") {
      return [
        ["Service type", values.service_type],
        ["Provider", values.provider],
        ["Service date", values.service_date ? day(values.service_date) : ""],
        ["Duration", values.duration],
        ["Vendor", values.vendor],
      ];
    }
    return [
      ["Passengers", list(values.passengers)],
      ["Airline", values.airline],
      ["PNR", values.pnr.toUpperCase()],
      ["Travel", [values.departure_date, values.return_date].filter(Boolean).map(day).join(" to ")],
      ["Route", values.route.toUpperCase()],
      ["Vendor", values.vendor],
    ];
  };
  type ReviewSection = { title: string; step: StepId; rows: Array<[string, string]> };
  /** The review's sections between the client and the payment: the service's own, then its prices. */
  const middleSections = (): ReviewSection[] => {
    const detailsTitle = steps.find((s) => s.id === "details")?.label ?? "Details";
    if (values.service !== "travel_package") {
      return [
        { title: detailsTitle, step: "details", rows: detailRows() },
        {
          title: "Pricing",
          step: "pricing",
          rows: [
            ...(f.discountUsed
              ? ([
                  ...(f.discountFx ? [["Discount currency", rateText(f.discountFx)]] : []),
                  ["Published fare", withNaira(parseAmount(values.published_fare), f.discountFx)],
                  ["Balance commission", withNaira(f.balanceCommission, f.discountFx)],
                ] as Array<[string, string]>)
              : []),
            ...(f.pricingFx ? ([["Pricing currency", rateText(f.pricingFx)]] as Array<[string, string]>) : []),
            ["Selling price", withNaira(f.selling, f.pricingFx)],
            ["Cost price", withNaira(f.cost, f.pricingFx)],
            ["Revenue", f.pricingFx ? `${inCurrency(f.revenue, f.pricingFx)} (${naira(f.revenueNaira)})` : naira(f.revenue)],
          ],
        },
      ];
    }
    const parts = packageParts(values, f.pricingFx);
    const counts: Record<string, number> = {};
    const componentSections: ReviewSection[] = values.components.map((component, index) => {
      counts[component.kind] = (counts[component.kind] ?? 0) + 1;
      const cf = parts[index];
      const own: Array<[string, string]> =
        component.kind === "ticket"
          ? [
              ["Passengers", list(component.passengers)],
              ["Airline", component.airline],
              ["PNR", component.pnr.toUpperCase()],
              ["Travel", [component.departure_date, component.return_date].filter(Boolean).map(day).join(" to ")],
              ["Route", component.route.toUpperCase()],
            ]
          : component.kind === "hotel"
            ? [
                ["Guests", list(component.guests)],
                ["Hotel", component.hotel_name],
                ["Location", component.location],
                ["Room type", component.room_type],
                ["Stay", [component.check_in, component.check_out].filter(Boolean).map(day).join(" to ")],
              ]
            : component.kind === "visa"
              ? [
                  ["Applicants", list(component.applicants)],
                  ["Visa country", component.country],
                  ["Visa type", component.visa_type],
                ]
              : [
                  ["Service type", component.service_type],
                  ["Provider", component.provider],
                  ["Service date", component.service_date ? day(component.service_date) : ""],
                  ["Duration", component.duration],
                ];
      return {
        title: `${COMPONENT_LABEL[component.kind]} ${counts[component.kind]}`,
        step: "pricing" as StepId,
        rows: [
          ...own,
          ["Vendor", component.vendor],
          ...((cf.discountFx ? [["Discount currency", rateText(cf.discountFx)]] : []) as Array<[string, string]>),
          ["Selling price", withNaira(cf.selling, f.pricingFx)],
          ["Cost price", withNaira(cf.cost, f.pricingFx)],
        ],
      };
    });
    return [
      { title: detailsTitle, step: "details", rows: detailRows() },
      ...componentSections,
      {
        title: "Package total",
        step: "pricing",
        rows: [
          ...((f.pricingFx ? [["Pricing currency", rateText(f.pricingFx)]] : []) as Array<[string, string]>),
          ["Total selling price", withNaira(f.selling, f.pricingFx)],
          ["Total cost price", withNaira(f.cost, f.pricingFx)],
          ["Total revenue", f.pricingFx ? `${inCurrency(f.revenue, f.pricingFx)} (${naira(f.revenueNaira)})` : naira(f.revenue)],
        ],
      },
    ];
  };
  const partyLabel = values.party_type === "affiliate" ? "Affiliate" : "Client";
  const steps = stepsFor(values.service);
  const current = steps[stepIndex(step)];
  const service = SERVICES[values.service];
  const people = PEOPLE[values.service];
  const intro: Record<StepId, string> = {
    service: "What is the request for?",
    payment: `Is the client paying in full now, or taking the ${service.noun} on credit?`,
    client:
      values.payment_type === "credit"
        ? "Pick the credit client. Only active clients are listed; their available balance is what they can still use."
        : values.service === "ticket"
          ? "Who is the ticket for? Affiliates are travel agencies booking through us."
          : `Who is the ${service.noun} for?`,
    details: {
      ticket: "The passengers as on the booking, and the flight.",
      visa: "The applicants, and the visa they are applying for.",
      hotel: "The guests, the hotel and the dates of the stay.",
      other_service: "The service, who provides it and when.",
      travel_package: "Who is travelling, when, and the package. These fill in its flights, hotels and visas.",
    }[values.service],
    pricing:
      values.service === "travel_package"
        ? "Add each flight, hotel, visa and other service, with its prices. The totals are worked out."
        : "Revenue is worked out from the selling and cost prices.",
    settlement:
      values.payment_type === "credit"
        ? "What this request takes from the client's credit."
        : "Cash requests are paid in full before they are submitted.",
    review: "Check everything once more. Each section can be changed.",
  };

  return (
    <div ref={top} className="scroll-mt-4 space-y-6">
      <Stepper
        steps={steps}
        current={step}
        reached={reached}
        locked={editing ? LOCKED_WHEN_EDITING : undefined}
        onGo={(target) => go(target)}
      />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start">
        <div className="min-w-0 rounded-xl border border-border bg-card shadow-[0_1px_3px_rgba(9,9,11,0.05),0_8px_24px_-12px_rgba(9,9,11,0.08)]">
          <div className="border-b border-border px-5 py-4 sm:px-7 sm:py-5">
            <p className="text-xs font-medium text-muted-foreground tabular-nums">
              Step {stepIndex(step) + 1} of {steps.length}
            </p>
            <h2 ref={heading} tabIndex={-1} className="mt-0.5 text-lg font-semibold tracking-tight text-foreground outline-none">
              {current.label}
            </h2>
            <p className="mt-1 text-sm text-muted-foreground">{intro[step]}</p>
          </div>

          <div className="px-5 py-6 sm:px-7">
            {serverError ? (
              <p role="alert" className="mb-5 flex gap-2 rounded-lg bg-[#dc2626]/[0.06] px-3 py-2.5 text-sm text-destructive-text">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                {serverError}
              </p>
            ) : null}

            {/* 1. Service */}
            {step === "service" ? (
              <div role="radiogroup" aria-label="Service" className="grid gap-3 sm:grid-cols-2">
                {SERVICE_CHOICES.filter((option) => !allowedServices || allowedServices.includes(option.service)).map((option) => {
                  const Icon = SERVICE_ICONS[option.service];
                  const selected = chosen && values.service === option.service;
                  return (
                    <button
                      key={option.service}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      onClick={() => {
                        set("service", option.service);
                        setChosen(true);
                        go("payment");
                      }}
                      className={cn(
                        "group flex items-start gap-4 rounded-xl border p-5 text-left outline-none transition-[border-color,background-color,box-shadow] duration-150",
                        "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                        selected
                          ? "border-[#0d47a1] bg-[#0d47a1]/[0.04] shadow-[0_0_0_1px_#0d47a1] dark:border-[#38bdf8] dark:shadow-[0_0_0_1px_#38bdf8]"
                          : "border-border hover:border-foreground/30 hover:bg-muted/30",
                      )}
                    >
                      <span
                        className={cn(
                          "flex size-11 shrink-0 items-center justify-center rounded-lg transition-colors",
                          selected ? "bg-[#0d47a1] text-white" : "bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]",
                        )}
                      >
                        <Icon className="size-5" aria-hidden="true" />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-2 font-semibold text-foreground">
                          {SERVICES[option.service].label}
                          {selected ? <Check className="size-4 text-[#0d47a1] dark:text-[#38bdf8]" aria-hidden="true" /> : null}
                        </span>
                        <span className="mt-1 block text-sm text-muted-foreground">{option.text}</span>
                      </span>
                      <ArrowRight
                        className="mt-3 size-4 text-muted-foreground transition-transform duration-150 group-hover:translate-x-0.5"
                        aria-hidden="true"
                      />
                    </button>
                  );
                })}
              </div>
            ) : null}

            {/* 2. Payment type */}
            {step === "payment" ? (
              <div role="radiogroup" aria-label="Payment type" className="grid gap-3 sm:grid-cols-2">
                {(
                  [
                    { value: "cash", icon: Banknote, title: "Cash", text: "Paid in full. You attach the payment evidence." },
                    { value: "credit", icon: Briefcase, title: "Credit", text: "On a credit client's account. You choose the client next." },
                  ] as const
                ).map((option) => {
                  const selected = values.payment_type === option.value;
                  return (
                    <button
                      key={option.value}
                      type="button"
                      role="radio"
                      aria-checked={selected}
                      onClick={() => {
                        if (values.payment_type !== option.value) {
                          set("payment_type", option.value);
                          set("client", null);
                          setPickingClient(true);
                        }
                        go("client");
                      }}
                      className={cn(
                        "group flex items-start gap-4 rounded-xl border p-5 text-left outline-none transition-[border-color,background-color,box-shadow] duration-150",
                        "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                        selected
                          ? "border-[#0d47a1] bg-[#0d47a1]/[0.04] shadow-[0_0_0_1px_#0d47a1] dark:border-[#38bdf8] dark:shadow-[0_0_0_1px_#38bdf8]"
                          : "border-border hover:border-foreground/30 hover:bg-muted/30",
                      )}
                    >
                      <span
                        className={cn(
                          "flex size-11 shrink-0 items-center justify-center rounded-lg transition-colors",
                          selected ? "bg-[#0d47a1] text-white" : "bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]",
                        )}
                      >
                        <option.icon className="size-5" aria-hidden="true" />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-2 font-semibold text-foreground">
                          {option.title}
                          {selected ? <Check className="size-4 text-[#0d47a1] dark:text-[#38bdf8]" aria-hidden="true" /> : null}
                        </span>
                        <span className="mt-1 block text-sm text-muted-foreground">{option.text}</span>
                      </span>
                      <ArrowRight
                        className="mt-3 size-4 text-muted-foreground transition-transform duration-150 group-hover:translate-x-0.5"
                        aria-hidden="true"
                      />
                    </button>
                  );
                })}
                {err("payment_type") ? <p className="text-xs text-destructive-text">{err("payment_type")}</p> : null}
              </div>
            ) : null}

            {/* 2. Client */}
            {step === "client" ? (
              <div className="space-y-6">
                {values.service === "ticket" ? (
                <Group title="Booking for">
                  <Segmented
                    name="Booking for"
                    value={values.party_type}
                    onChange={(value) => set("party_type", value)}
                    options={[
                      { value: "client", label: "Client" },
                      { value: "affiliate", label: "Affiliate" },
                    ]}
                  />
                  {values.party_type === "affiliate" ? (
                    <p className="mt-2 text-xs text-muted-foreground">Affiliate tickets need the full discount section on the pricing step.</p>
                  ) : null}
                </Group>
                ) : null}

                {values.payment_type === "credit" ? (
                  <Group
                    title={`Credit ${partyLabel.toLowerCase()}`}
                    aside={
                      values.client && !pickingClient && !editing ? (
                        <Button type="button" variant="ghost" size="sm" onClick={() => setPickingClient(true)}>
                          <Pencil className="mr-1.5 size-3.5" />
                          Change
                        </Button>
                      ) : null
                    }
                  >
                    {values.client && !pickingClient ? (
                      <div className="rounded-lg bg-muted/40 p-4">
                        <p className="font-semibold text-foreground">{values.client.name}</p>
                        <p className="mt-0.5 text-xs text-muted-foreground">
                          {values.client.tin ? (
                            <>
                              TIN <span className="font-mono">{values.client.tin}</span> ·{" "}
                            </>
                          ) : null}
                          {values.client.currency} · {values.client.credit_days} credit days
                        </p>
                        <dl className="mt-3 grid gap-3 text-xs sm:grid-cols-2">
                          <div>
                            <dt className="text-muted-foreground">Relationship manager</dt>
                            <dd className="mt-0.5 text-foreground">{personName(values.client.relationship_manager)}</dd>
                          </div>
                          <div>
                            <dt className="text-muted-foreground">Referrer</dt>
                            <dd className="mt-0.5 text-foreground">{personName(values.client.referrer)}</dd>
                          </div>
                        </dl>
                        <div className="mt-4">
                          <CreditMeter
                            currency={values.client.currency}
                            limit={Number(values.client.credit_limit)}
                            utilization={Number(values.client.credit_utilization)}
                            requested={null}
                          />
                        </div>
                      </div>
                    ) : (
                      <CreditClientPicker
                        selectedId={values.client?.id}
                        onPick={(client) => {
                          set("client", client);
                          setPickingClient(false);
                        }}
                      />
                    )}
                    {err("client_id") ? <p className="mt-2 text-xs text-destructive-text">{err("client_id")}</p> : null}
                  </Group>
                ) : (
                  <Group title={`${partyLabel} name`}>
                    <Field
                      id="ticket-client_name"
                      label={`${partyLabel} name`}
                      required
                      error={err("client_name")}
                      hint="As it should appear in the request title, e.g. AFRIWINGS."
                    >
                      {text("client_name", { maxLength: 200, autoComplete: "off" })}
                    </Field>
                    <div className="mt-4 grid gap-4 sm:grid-cols-2">
                      <StaffPicker
                        kind="relationship_manager"
                        id="ticket-relationship_manager"
                        label="Relationship manager (optional)"
                        value={values.relationship_manager}
                        onChange={(person) => set("relationship_manager", person)}
                        error={err("relationship_manager_id")}
                      />
                      <StaffPicker
                        kind="referrer"
                        id="ticket-referrer"
                        label="Referrer (optional)"
                        value={values.referrer}
                        onChange={(person) => set("referrer", person)}
                        error={err("referrer_id")}
                      />
                    </div>
                  </Group>
                )}
              </div>
            ) : null}

            {/* 3. The service's own details */}
            {step === "details" ? (
              <div className="space-y-6">
                {people ? (
                <Group title={people.many}>
                  <ol className="space-y-2">
                    {values[people.field].map((name, index) => (
                      <li key={index} className="flex items-center gap-2">
                        <span className="w-5 shrink-0 text-right text-xs tabular-nums text-muted-foreground" aria-hidden="true">
                          {index + 1}
                        </span>
                        <Input
                          aria-label={`${people.one} ${index + 1}`}
                          value={name}
                          maxLength={150}
                          placeholder="SURNAME/FIRST NAME"
                          aria-invalid={Boolean(err(people.field)) && !name.trim()}
                          onChange={(event) =>
                            set(people.field, values[people.field].map((current, i) => (i === index ? event.target.value : current)))
                          }
                        />
                        {values[people.field].length > 1 ? (
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={`Remove ${people.one.toLowerCase()} ${index + 1}`}
                            onClick={() => set(people.field, values[people.field].filter((_, i) => i !== index))}
                          >
                            <Trash2 className="size-4" />
                          </Button>
                        ) : null}
                      </li>
                    ))}
                  </ol>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="mt-2 ml-5 text-[#0d47a1] dark:text-[#38bdf8]"
                    onClick={() => set(people.field, [...values[people.field], ""])}
                  >
                    <Plus className="mr-1.5 size-3.5" />
                    Add {people.one.toLowerCase()}
                  </Button>
                  {err(people.field) ? <p className="mt-1 ml-7 text-xs text-destructive-text">{err(people.field)}</p> : null}
                </Group>
                ) : null}

                {values.service === "ticket" ? (
                <Group title="Flight">
                  <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                    <Field id="ticket-airline" label="Airline" required error={err("airline")}>
                      <SuggestInput
                        id="ticket-airline"
                        service="ticket"
                        field="airline"
                        value={values.airline}
                        onValueChange={(value) => set("airline", value)}
                        maxLength={100}
                        {...invalid("airline")}
                      />
                    </Field>
                    <Field id="ticket-pnr" label="PNR / booking reference" required error={err("pnr")} hint="5 to 8 letters and numbers.">
                      {text("pnr", { maxLength: 8, placeholder: "e.g. AB3ZKB", className: "font-mono uppercase placeholder:normal-case" })}
                    </Field>
                    <Field id="ticket-departure_date" label="Departure date" required error={err("departure_date")}>
                      {text("departure_date", { type: "date" })}
                    </Field>
                    <Field id="ticket-return_date" label="Return date" error={err("return_date")} hint="Leave empty for a one-way ticket.">
                      {text("return_date", { type: "date", min: values.departure_date || undefined })}
                    </Field>
                    <Field id="ticket-route" label="Route" required error={err("route")} hint="Airport codes joined by hyphens.">
                      {text("route", { maxLength: 100, placeholder: "e.g. LOS-ABV or LOS-SEZ-LOS", className: "font-mono uppercase placeholder:normal-case" })}
                    </Field>
                    <Field id="ticket-vendor" label="Vendor / processing agent" required error={err("vendor")}>
                      <SuggestInput
                        id="ticket-vendor"
                        service="ticket"
                        field="vendor"
                        value={values.vendor}
                        onValueChange={(value) => set("vendor", value)}
                        maxLength={150}
                        {...invalid("vendor")}
                      />
                    </Field>
                  </div>
                </Group>
                ) : null}

                {values.service === "travel_package" ? (
                  <>
                    <Group title="Package">
                      <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                        <Field id="ticket-travel_start" label="Travel start date" required error={err("travel_start")}>
                          {text("travel_start", { type: "date" })}
                        </Field>
                        <Field id="ticket-travel_end" label="Travel end date" error={err("travel_end")} hint="Leave empty for a one-way trip.">
                          {text("travel_end", { type: "date", min: values.travel_start || undefined })}
                        </Field>
                        <Field
                          id="ticket-package_name"
                          label="Package name / description"
                          required
                          error={err("package_name")}
                          hint='e.g. "Dubai Business Trip".'
                        >
                          {text("package_name", { maxLength: 200 })}
                        </Field>
                        <Field
                          id="ticket-primary_vendor"
                          label="Primary vendor / coordinator"
                          required
                          error={err("primary_vendor")}
                          hint="Fills in each component's vendor."
                        >
                          {text("primary_vendor", { maxLength: 150 })}
                        </Field>
                      </div>
                    </Group>
                    <Group
                      title="Pricing currency"
                      aside={
                        f.credit ? (
                          <span className="text-xs text-muted-foreground">
                            {values.client?.name} is billed in {values.client?.currency === "NGN" ? "Naira" : values.client?.currency}
                          </span>
                        ) : (
                          <Toggle checked={values.pricing_fx} onChange={(value) => set("pricing_fx", value)} label="Priced in another currency" />
                        )
                      }
                    >
                      {f.pricingFx ? (
                        <CurrencyFields
                          id="ticket-pricing"
                          fx={f.pricingFx}
                          fixed={f.foreignClient ? values.client?.currency : null}
                          currency={values.pricing_currency}
                          rate={values.pricing_rate}
                          onCurrency={(value) => set("pricing_currency", value)}
                          onRate={(value) => set("pricing_rate", value)}
                          currencyError={err("pricing_currency")}
                          rateError={err("pricing_rate")}
                          rateHint="One currency and rate for the whole package: every component is priced in it."
                        />
                      ) : (
                        <p className="text-sm text-muted-foreground">
                          {f.credit
                            ? "Every component is priced in Naira."
                            : "Every component is priced in Naira. Turn this on to price the whole package in USD, AED, GBP or EUR."}
                        </p>
                      )}
                    </Group>
                  </>
                ) : null}

                {values.service === "visa" ? (
                  <Group title="Visa">
                    <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                      <Field id="ticket-country" label="Visa country" required error={err("country")}>
                        {suggest("country", 100)}
                      </Field>
                      <Field id="ticket-visa_type" label="Visa type" required error={err("visa_type")}>
                        {suggest("visa_type", 100)}
                      </Field>
                      <Field id="ticket-vendor" label="Vendor / processing agent" required error={err("vendor")}>
                        {suggest("vendor", 150)}
                      </Field>
                    </div>
                  </Group>
                ) : null}

                {values.service === "hotel" ? (
                  <Group title="Hotel">
                    <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                      <Field id="ticket-check_in" label="Check-in date" required error={err("check_in")}>
                        {text("check_in", { type: "date" })}
                      </Field>
                      <Field id="ticket-check_out" label="Check-out date" required error={err("check_out")}>
                        {text("check_out", { type: "date", min: values.check_in || undefined })}
                      </Field>
                      <Field id="ticket-hotel_name" label="Hotel name" required error={err("hotel_name")}>
                        {suggest("hotel_name", 150)}
                      </Field>
                      <Field id="ticket-location" label="Location (city, country)" required error={err("location")}>
                        {suggest("location", 150)}
                      </Field>
                      <Field id="ticket-room_type" label="Room type" error={err("room_type")} hint="e.g. Deluxe double.">
                        {text("room_type", { maxLength: 150 })}
                      </Field>
                      <Field
                        id="ticket-vendor"
                        label="Vendor / booking platform"
                        required
                        error={err("vendor")}
                        hint="e.g. Booking.com, or direct."
                      >
                        {suggest("vendor", 150)}
                      </Field>
                    </div>
                  </Group>
                ) : null}

                {values.service === "other_service" ? (
                  <Group title="Service">
                    <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                      <Field
                        id="ticket-service_type"
                        label="Service type"
                        required
                        error={err("service_type")}
                        hint="Car hire, insurance, certificate and so on."
                      >
                        {suggest("service_type", 100)}
                      </Field>
                      <Field id="ticket-provider" label="Service provider / company" required error={err("provider")}>
                        {suggest("provider", 150)}
                      </Field>
                      <Field id="ticket-service_date" label="Service date" required error={err("service_date")}>
                        {text("service_date", { type: "date" })}
                      </Field>
                      <Field id="ticket-duration" label="Duration" required error={err("duration")} hint="e.g. 30 days.">
                        {text("duration", { maxLength: 100 })}
                      </Field>
                      <Field id="ticket-vendor" label="Vendor / supplier" required error={err("vendor")}>
                        {suggest("vendor", 150)}
                      </Field>
                    </div>
                  </Group>
                ) : null}
              </div>
            ) : null}

            {/* 4. A package's components */}
            {step === "pricing" && values.service === "travel_package" ? (
              <PackageComponents
                values={values}
                errors={errors}
                pricingFx={f.pricingFx}
                onChange={(components) => {
                  set("components", components);
                  setErrors((current) =>
                    Object.fromEntries(Object.entries(current).filter(([key]) => !key.startsWith("components"))),
                  );
                }}
              />
            ) : null}

            {/* 4. Pricing */}
            {step === "pricing" && values.service !== "travel_package" ? (
              <div className="space-y-6">
                {values.service === "ticket" ? (
                <Group
                  title="Discount"
                  aside={
                    values.party_type === "affiliate" ? (
                      <span className="text-xs text-muted-foreground">Required for affiliates</span>
                    ) : (
                      <Toggle checked={values.discount} onChange={(value) => set("discount", value)} label="Airline commission" />
                    )
                  }
                >
                  {f.discountUsed ? (
                    <div className="space-y-5">
                      <Toggle
                        checked={values.discount_fx}
                        onChange={(value) => set("discount_fx", value)}
                        label="Discount in another currency"
                      />
                      {f.discountFx ? (
                        <CurrencyFields
                          id="ticket-discount"
                          fx={f.discountFx}
                          currency={values.discount_currency}
                          rate={values.discount_rate}
                          onCurrency={(value) => set("discount_currency", value)}
                          onRate={(value) => set("discount_rate", value)}
                          currencyError={err("discount_currency")}
                          rateError={err("discount_rate")}
                        />
                      ) : null}
                      <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
                        <Field
                          id="ticket-published_fare"
                          label={`Published fare (${symbol(f.discountFx)})`}
                          required
                          error={err("published_fare")}
                          hint={nairaHint(parseAmount(values.published_fare), f.discountFx) ?? "The airline's fare."}
                        >
                          {text("published_fare", { inputMode: "decimal" })}
                        </Field>
                        <Field
                          id="ticket-net_commission"
                          label={`Net commission (${symbol(f.discountFx)})`}
                          required
                          error={err("net_commission")}
                          hint={nairaHint(parseAmount(values.net_commission), f.discountFx) ?? "After withholding tax."}
                        >
                          {text("net_commission", { inputMode: "decimal" })}
                        </Field>
                        <Field
                          id="ticket-commission_given"
                          label={`Commission given (${symbol(f.discountFx)})`}
                          required
                          error={err("commission_given")}
                          hint={nairaHint(parseAmount(values.commission_given), f.discountFx) ?? "To the customer."}
                        >
                          {text("commission_given", { inputMode: "decimal" })}
                        </Field>
                      </div>
                      <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                        <Computed
                          label="Balance commission"
                          hint="Net commission − commission given: what the company keeps."
                          value={withNaira(f.balanceCommission, f.discountFx)}
                          tone={f.balanceCommission !== null && f.balanceCommission < 0 ? "bad" : undefined}
                        />
                        <Computed
                          label="Cost price"
                          hint={
                            currencyOf(f.discountFx) === currencyOf(f.pricingFx)
                              ? "Published fare − net commission."
                              : `Published fare − net commission, in ${currencyOf(f.pricingFx) === "NGN" ? "Naira" : currencyOf(f.pricingFx)} at the rates above.`
                          }
                          value={withNaira(f.costFromDiscount, f.pricingFx)}
                        />
                      </div>
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      Turn this on when the airline gives a commission; the cost price is then worked out from it.
                    </p>
                  )}
                </Group>
                ) : null}

                <Group
                  title="Prices"
                  aside={
                    f.credit ? (
                      <span className="text-xs text-muted-foreground">
                        {values.client?.name} is billed in {values.client?.currency === "NGN" ? "Naira" : values.client?.currency}
                      </span>
                    ) : (
                      <Toggle checked={values.pricing_fx} onChange={(value) => set("pricing_fx", value)} label="Priced in another currency" />
                    )
                  }
                >
                  <div className="space-y-5">
                    {f.pricingFx ? (
                      <CurrencyFields
                        id="ticket-pricing"
                        fx={f.pricingFx}
                        fixed={f.foreignClient ? values.client?.currency : null}
                        currency={values.pricing_currency}
                        rate={values.pricing_rate}
                        onCurrency={(value) => set("pricing_currency", value)}
                        onRate={(value) => set("pricing_rate", value)}
                        currencyError={err("pricing_currency")}
                        rateError={err("pricing_rate")}
                        rateHint={f.foreignClient ? `The client's credit is charged the selling price in ${values.client?.currency}.` : undefined}
                      />
                    ) : null}
                    <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
                      <Field
                        id="ticket-selling_price"
                        label={`Selling price (${symbol(f.pricingFx)})`}
                        required
                        error={err("selling_price")}
                        hint={nairaHint(f.selling, f.pricingFx)}
                      >
                        {text("selling_price", { inputMode: "decimal" })}
                      </Field>
                      {f.discountUsed ? (
                        <Computed label={`Cost price (${symbol(f.pricingFx)})`} value={inCurrency(f.costFromDiscount, f.pricingFx)} hint={nairaHint(f.cost, f.pricingFx)} />
                      ) : (
                        <Field
                          id="ticket-cost_price"
                          label={`Cost price (${symbol(f.pricingFx)})`}
                          required
                          error={err("cost_price")}
                          hint={nairaHint(f.cost, f.pricingFx)}
                        >
                          {text("cost_price", { inputMode: "decimal" })}
                        </Field>
                      )}
                      <Computed
                        label="Revenue"
                        value={inCurrency(f.revenue, f.pricingFx)}
                        hint={f.pricingFx ? `= ${naira(f.revenueNaira)}` : undefined}
                        tone={negativeRevenue(f) ? "bad" : zeroRevenue(f) ? "warn" : undefined}
                      />
                    </div>
                  </div>
                  {zeroRevenue(f) && !negativeRevenue(f) ? (
                    <p className="mt-3 text-xs text-amber-800 dark:text-amber-200">
                      No profit on this transaction. You will be asked to confirm it before submitting.
                    </p>
                  ) : null}
                </Group>
              </div>
            ) : null}

            {/* 5. Payment */}
            {step === "settlement" ? (
              values.payment_type === "cash" ? (
                <div className="space-y-6">
                  <Group
                    title="Amount received"
                    aside={<Toggle checked={values.payment_fx} onChange={(value) => set("payment_fx", value)} label="Paid in another currency" />}
                  >
                    <div className="space-y-5">
                      {f.paymentFx ? (
                        <CurrencyFields
                          id="ticket-payment"
                          fx={f.paymentFx}
                          currency={values.payment_currency}
                          rate={values.payment_rate}
                          onCurrency={(value) => set("payment_currency", value)}
                          onRate={(value) => set("payment_rate", value)}
                          currencyError={err("payment_currency")}
                          rateError={err("payment_rate")}
                        />
                      ) : null}
                      <Field
                        id="ticket-amount_paid"
                        label={`Amount received from the client (${symbol(f.paymentFx)})`}
                        required
                        error={err("amount_paid")}
                        hint={paidHint()}
                        className="max-w-sm"
                      >
                        {text("amount_paid", { inputMode: "decimal" })}
                      </Field>
                      {f.partPaid ? (
                        <div className="space-y-3 rounded-lg bg-amber-500/10 px-3 py-3">
                          <p className="flex gap-2 text-sm text-amber-900 dark:text-amber-100">
                            <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                            {f.nothingPaid ? "Nothing received yet" : "A part payment"}
                            {f.owed !== null
                              ? `: ${currencyOf(f.paymentFx) === currencyOf(f.pricingFx) ? inCurrency(f.owed, f.pricingFx) : naira(f.owed)} still owed`
                              : ""}
                            . It needs a first approval and then the ED&apos;s. Later payments are added once it is reviewed.
                          </p>
                          <Field id="ticket-part_payment_reason" label="Why the client paid less" required error={err("part_payment_reason")}>
                            <Textarea
                              id="ticket-part_payment_reason"
                              value={values.part_payment_reason}
                              maxLength={1000}
                              rows={2}
                              onChange={(event) => set("part_payment_reason", event.target.value)}
                              {...invalid("part_payment_reason")}
                            />
                          </Field>
                        </div>
                      ) : null}
                    </div>
                  </Group>
                  {f.nothingPaid ? null : (
                  <Group title="Payment evidence">
                    <EvidenceDrop
                      attached={attached}
                      onChoose={(file) => {
                        set("evidence_file", file);
                        set("evidence", null);
                      }}
                      onRemove={() => {
                        set("evidence_file", null);
                        set("evidence", null);
                      }}
                      error={err("evidence")}
                      onError={(message) => setErrors((current) => ({ ...current, evidence: message }))}
                    />
                    {err("evidence") ? (
                      <p id="ticket-evidence-error" className="mt-2 text-xs text-destructive-text">
                        {err("evidence")}
                      </p>
                    ) : null}
                  </Group>
                  )}
                </div>
              ) : values.client ? (
                <div className="space-y-5">
                  <CreditMeter
                    currency={values.client.currency}
                    limit={Number(values.client.credit_limit)}
                    utilization={Number(values.client.credit_utilization)}
                    requested={f.requested}
                  />
                  {f.needsApproval ? (
                    <p className="flex gap-2 rounded-lg bg-amber-500/10 px-3 py-2.5 text-sm text-amber-900 dark:text-amber-100">
                      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                      This takes {values.client.name} over its credit limit. It will need a first approval and then the
                      ED&apos;s before the ticket is issued; the balance changes only then.
                    </p>
                  ) : (
                    <p className="flex gap-2 rounded-lg bg-[#16a34a]/10 px-3 py-2.5 text-sm text-success-text">
                      <Check className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                      Within the credit limit. The amount comes off the balance as soon as you submit.
                    </p>
                  )}
                </div>
              ) : null
            ) : null}

            {/* 6. Review */}
            {step === "review" ? (
              <div className="space-y-6">
                {(
                  [
                    {
                      title: "Client",
                      step: "client",
                      rows: [
                        ["Payment", values.payment_type === "credit" ? "Credit" : "Cash"],
                        [partyLabel, values.payment_type === "credit" ? values.client?.name ?? "—" : values.client_name],
                        [
                          "Relationship manager",
                          personName(
                            values.payment_type === "credit" ? values.client?.relationship_manager : values.relationship_manager,
                          ),
                        ],
                        ["Referrer", personName(values.payment_type === "credit" ? values.client?.referrer : values.referrer)],
                      ],
                    },
                    ...middleSections(),
                    {
                      title: "Payment",
                      step: "settlement",
                      rows:
                        values.payment_type === "cash"
                          ? [
                              ...((f.paymentFx ? [["Payment currency", rateText(f.paymentFx)]] : []) as Array<[string, string]>),
                              ["Amount received", withNaira(f.paid, f.paymentFx)],
                              ["Evidence", f.nothingPaid ? "Not needed: nothing received" : attached?.name ?? "—"],
                              ...((f.partPaid ? [["Why the client paid less", values.part_payment_reason.trim()]] : []) as Array<
                                [string, string]
                              >),
                            ]
                          : [
                              ["Requested", f.requested === null || !values.client ? "—" : formatMoney(f.requested, values.client.currency)],
                              [
                                "Balance after",
                                f.balanceAfter === null || !values.client ? "—" : formatMoney(f.balanceAfter, values.client.currency),
                              ],
                            ],
                    },
                  ] as Array<{ title: string; step: StepId; rows: Array<[string, string]> }>
                ).map((section) => (
                  <section key={`${section.step}-${section.title}`} className="border-t border-border pt-5 first:border-t-0 first:pt-0">
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <h3 className="text-sm font-semibold text-foreground">{section.title}</h3>
                      <Button type="button" variant="ghost" size="sm" onClick={() => go(section.step)} aria-label={`Change ${section.title}`}>
                        <Pencil className="mr-1.5 size-3.5" />
                        Change
                      </Button>
                    </div>
                    <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
                      {section.rows.map(([label, value]) => (
                        <div key={label} className="min-w-0">
                          <dt className="text-xs text-muted-foreground">{label}</dt>
                          <dd className="mt-0.5 break-words text-sm text-foreground">{value || "—"}</dd>
                        </div>
                      ))}
                    </dl>
                  </section>
                ))}

                {f.needsApproval || f.partPaid ? (
                  <p className="flex gap-2 rounded-lg bg-amber-500/10 px-3 py-2.5 text-sm text-amber-900 dark:text-amber-100">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    {f.needsApproval
                      ? "Over the credit limit: this goes for approval when you submit."
                      : editing
                        ? "Part paid: if more is now owed than was approved, it goes for approval again."
                        : "Part paid: this goes for approval when you submit."}
                  </p>
                ) : null}
                {zeroRevenue(f) ? (
                  <label className="flex cursor-pointer items-start gap-2.5 rounded-lg bg-amber-500/10 px-3 py-2.5 text-sm text-amber-900 dark:text-amber-100">
                    <input
                      type="checkbox"
                      checked={values.confirm_zero_revenue}
                      onChange={(event) => set("confirm_zero_revenue", event.target.checked)}
                      aria-invalid={Boolean(err("confirm_zero_revenue"))}
                      className="mt-0.5 size-4 accent-[#0d47a1]"
                    />
                    <span>
                      There is no profit on this transaction (revenue {inCurrency(f.revenue, f.pricingFx)}). Submit it anyway.
                      {err("confirm_zero_revenue") ? (
                        <span className="mt-1 block text-xs text-destructive-text">{err("confirm_zero_revenue")}</span>
                      ) : null}
                    </span>
                  </label>
                ) : null}
              </div>
            ) : null}
          </div>

          {step !== "service" ? (
            <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-4 sm:px-7">
              <Button
                type="button"
                variant="ghost"
                onClick={back}
                disabled={submitting || (Boolean(editing) && stepIndex(step) <= stepIndex("client"))}
              >
                <ArrowLeft className="mr-1.5 size-4" />
                Back
              </Button>
              {step === "review" ? (
                <Button
                  type="button"
                  onClick={submit}
                  disabled={submitting}
                  className="min-w-40 bg-[#0d47a1] text-white hover:bg-[#0a3880]"
                >
                  {submitting ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
                  {submitting
                    ? submitStage === "uploading"
                      ? "Uploading evidence…"
                      : submitStage === "saving"
                        ? editing
                          ? "Saving…"
                          : "Submitting…"
                        : "Checking…"
                    : f.needsApproval || (f.partPaid && !editing)
                      ? editing
                        ? "Resubmit for approval"
                        : "Submit for approval"
                      : editing
                        ? "Resubmit"
                        : "Submit request"}
                </Button>
              ) : (
                <Button
                  type="button"
                  onClick={next}
                  disabled={step === "client" && values.payment_type === "credit" && pickingClient && !values.client}
                  className="min-w-32 bg-[#0d47a1] text-white hover:bg-[#0a3880]"
                >
                  Continue
                  <ArrowRight className="ml-1.5 size-4" />
                </Button>
              )}
            </div>
          ) : (
            <div className="flex justify-start border-t border-border px-5 py-4 sm:px-7">
              <Button asChild variant="ghost">
                <Link href="/service-requests/requests">Cancel</Link>
              </Button>
            </div>
          )}
        </div>

        <SummaryRail values={values} />
      </div>
    </div>
  );
}
