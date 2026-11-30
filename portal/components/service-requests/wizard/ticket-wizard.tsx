"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Banknote,
  Briefcase,
  Check,
  Loader2,
  Lock,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";

import { CreditClientPicker } from "@/components/service-requests/credit-client-picker";
import { SuggestInput } from "@/components/service-requests/suggest-input";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { fieldErrors, formatMoney } from "@/lib/api/clients";
import {
  FOREIGN_CURRENCIES,
  amountOrNull,
  submitTicket,
  uploadEvidence,
  type Evidence,
  type ServiceRequestDetail,
  type TicketPayload,
} from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

import { CreditMeter } from "./credit-meter";
import { EvidenceDrop, type AttachedEvidence } from "./evidence-drop";
import { FIELD_STEP, STEPS, checkStep, figures, type Errors, type StepId, type TicketValues } from "./model";
import { Stepper } from "./stepper";
import { SummaryRail } from "./summary-rail";

const naira = (value: number | null) => (value === null ? "—" : formatMoney(value, "NGN"));
const stepIndex = (step: StepId) => STEPS.findIndex((s) => s.id === step);
const day = (date: string) => new Date(`${date}T00:00:00`).toLocaleDateString("en-GB", { dateStyle: "medium" });

// Small building blocks ------------------------------------------------------

function Field({
  id,
  label,
  required,
  hint,
  error,
  className,
  children,
}: {
  id: string;
  label: string;
  required?: boolean;
  hint?: string;
  error?: string;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <Label htmlFor={id}>
        <span>
          {label}
          {required ? <span className="text-destructive-text"> *</span> : null}
        </span>
      </Label>
      {children}
      {error ? (
        <p id={`${id}-error`} className="text-xs text-destructive-text">
          {error}
        </p>
      ) : hint ? (
        <p id={`${id}-hint`} className="text-xs text-muted-foreground">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

/** A group inside a step: a small heading, then its fields. Groups are separated by a rule, not boxed. */
function Group({ title, aside, children }: { title: string; aside?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="border-t border-border pt-6 first:border-t-0 first:pt-0">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Toggle({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="inline-flex items-center gap-2 rounded-md text-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
    >
      <span
        className={cn(
          "relative h-5 w-9 shrink-0 rounded-full transition-colors",
          checked ? "bg-[#0d47a1] dark:bg-[#38bdf8]" : "bg-muted-foreground/30",
        )}
      >
        <span
          className={cn(
            "absolute top-0.5 size-4 rounded-full bg-white shadow-[0_1px_2px_rgba(0,0,0,0.25)] transition-[left] duration-200 ease-out",
            checked ? "left-[18px]" : "left-0.5",
          )}
        />
      </span>
      {label}
    </button>
  );
}

function Segmented<T extends string>({
  name,
  value,
  options,
  onChange,
}: {
  name: string;
  value: T;
  options: Array<{ value: T; label: string }>;
  onChange: (value: T) => void;
}) {
  return (
    <div role="radiogroup" aria-label={name} className="inline-flex rounded-lg border border-border bg-muted/60 p-1">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          role="radio"
          aria-checked={value === option.value}
          onClick={() => onChange(option.value)}
          className={cn(
            "rounded-md px-4 py-1.5 text-sm font-semibold outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring",
            value === option.value ? "bg-[#0d47a1] text-white shadow-xs" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

function Computed({ label, value, tone, hint }: { label: string; value: string; tone?: "bad" | "warn"; hint?: string }) {
  return (
    <div className="space-y-1.5">
      <span className="flex items-center gap-1.5 text-sm font-medium">
        {label}
        <Lock className="size-3 text-muted-foreground" aria-label="Worked out for you" />
      </span>
      <p
        className={cn(
          "flex h-9 items-center rounded-md bg-muted/60 px-3 text-sm tabular-nums",
          tone === "bad" ? "text-destructive-text" : tone === "warn" ? "text-amber-800 dark:text-amber-200" : "text-foreground",
        )}
      >
        {value}
      </p>
      {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

// The wizard -----------------------------------------------------------------

type Props = {
  initial: TicketValues;
  /** The cancelled or rejected request this copies, if any. Copies open on the review step. */
  createdFrom: string | null;
  onSubmitted: (request: ServiceRequestDetail) => void;
};

export function TicketWizard({ initial, createdFrom, onSubmitted }: Props) {
  const [values, setValues] = useState<TicketValues>(initial);
  const [step, setStep] = useState<StepId>(createdFrom ? "review" : "payment");
  const [reached, setReached] = useState(createdFrom ? STEPS.length - 1 : 0);
  const [errors, setErrors] = useState<Errors>({});
  const [submitting, setSubmitting] = useState(false);
  const [submitStage, setSubmitStage] = useState<"checking" | "uploading" | "saving">("checking");
  const [serverError, setServerError] = useState("");
  const [pickingClient, setPickingClient] = useState(!initial.client);
  const submitted = useRef(false);
  const heading = useRef<HTMLHeadingElement | null>(null);
  const top = useRef<HTMLDivElement | null>(null);
  const f = figures(values);
  const attached: AttachedEvidence = values.evidence_file
    ? { name: values.evidence_file.name, type: values.evidence_file.type, size: values.evidence_file.size, kept: false }
    : values.evidence
      ? { name: values.evidence.file_name, type: values.evidence.content_type, size: values.evidence.size, kept: true }
      : null;

  const set = useCallback(<K extends keyof TicketValues>(field: K, value: TicketValues[K]) => {
    setValues((current) => ({ ...current, [field]: value }));
    setErrors((current) => {
      const key = field === "client" ? "client_id" : (field as string);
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

  function payload(evidence: Evidence | null): TicketPayload {
    const credit = values.payment_type === "credit" && values.client;
    const usesForeign = f.foreignClient || values.foreign;
    return {
      payment_type: values.payment_type ?? "cash",
      party_type: values.party_type,
      client_id: credit ? values.client!.id : null,
      client_name: credit ? undefined : values.client_name.trim(),
      passengers: values.passengers.map((name) => name.trim()).filter(Boolean),
      airline: values.airline.trim(),
      pnr: values.pnr.replace(/\s/g, "").toUpperCase(),
      departure_date: values.departure_date,
      return_date: values.return_date || null,
      route: values.route.replace(/\s/g, "").toUpperCase(),
      vendor: values.vendor.trim(),
      published_fare: f.discountUsed ? amountOrNull(values.published_fare) : null,
      net_commission: f.discountUsed ? amountOrNull(values.net_commission) : null,
      commission_given: f.discountUsed ? amountOrNull(values.commission_given) : null,
      selling_price: amountOrNull(values.selling_price) ?? "",
      cost_price: f.discountUsed ? null : amountOrNull(values.cost_price),
      confirm_zero_revenue: values.confirm_zero_revenue,
      foreign_currency: usesForeign ? f.foreignCurrency : "",
      foreign_amount: usesForeign ? amountOrNull(values.foreign_amount) : null,
      exchange_rate: usesForeign ? amountOrNull(values.exchange_rate) : null,
      amount_paid: values.payment_type === "cash" ? amountOrNull(values.amount_paid) : null,
      evidence: values.payment_type === "cash" ? evidence : null,
      created_from: createdFrom,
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
      const cash = values.payment_type === "cash";
      const file = cash ? values.evidence_file : null;
      // 1. Check the whole request first. A file is only described, not sent,
      //    so a request with mistakes never puts anything in storage.
      const described: Evidence | null = file
        ? { object_key: "", file_name: file.name, content_type: file.type, size: file.size }
        : values.evidence;
      await submitTicket({ ...payload(cash ? described : null), check_only: true });
      // 2. Only now upload the chosen file, and keep the result so a retry does not upload it again.
      let evidence = values.evidence;
      if (file) {
        setSubmitStage("uploading");
        evidence = await uploadEvidence(file);
        setValues((current) => ({ ...current, evidence, evidence_file: null }));
      }
      // 3. Save the request.
      setSubmitStage("saving");
      const created = await submitTicket(payload(cash ? evidence : null));
      submitted.current = true;
      onSubmitted(created);
    } catch (error) {
      const byField = fieldErrors(error);
      const fields = Object.keys(byField);
      if (fields.length) {
        // Send them to the first step with a problem, with every message on it.
        const first = STEPS.find((s) => fields.some((field) => FIELD_STEP[field] === s.id))?.id ?? "review";
        go(first);
        setErrors(byField);
        setServerError("The request was not submitted. Correct the fields marked in red and continue.");
      } else {
        setServerError(
          error instanceof Error && !("isAxiosError" in error)
            ? error.message
            : extractApiErrorMessage(error, "The request could not be submitted. Try again."),
        );
      }
    } finally {
      setSubmitting(false);
      setSubmitStage("checking");
    }
  }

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
  const partyLabel = values.party_type === "affiliate" ? "Affiliate" : "Client";
  const current = STEPS[stepIndex(step)];
  const intro: Record<StepId, string> = {
    payment: "Is the client paying in full now, or taking the ticket on credit?",
    client:
      values.payment_type === "credit"
        ? "Pick the credit client. Only active clients are listed; their available balance is what they can still use."
        : "Who is the ticket for? Affiliates are travel agencies booking through us.",
    flight: "The passengers as on the booking, and the flight.",
    pricing: "Revenue is worked out from the selling and cost prices.",
    settlement:
      values.payment_type === "credit"
        ? "What this request takes from the client's credit."
        : "Cash requests are paid in full before they are submitted.",
    review: "Check everything once more. Each section can be changed.",
  };

  return (
    <div ref={top} className="scroll-mt-4 space-y-6">
      <Stepper current={step} reached={reached} onGo={(target) => go(target)} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start">
        <div className="min-w-0 rounded-xl border border-border bg-card shadow-[0_1px_3px_rgba(9,9,11,0.05),0_8px_24px_-12px_rgba(9,9,11,0.08)]">
          <div className="border-b border-border px-5 py-4 sm:px-7 sm:py-5">
            <p className="text-xs font-medium text-muted-foreground tabular-nums">
              Step {stepIndex(step) + 1} of {STEPS.length}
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

            {/* 1. Payment type */}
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

                {values.payment_type === "credit" ? (
                  <Group
                    title={`Credit ${partyLabel.toLowerCase()}`}
                    aside={
                      values.client && !pickingClient ? (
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
                          TIN <span className="font-mono">{values.client.tin}</span> · {values.client.currency} ·{" "}
                          {values.client.credit_days} credit days
                        </p>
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
                  </Group>
                )}
              </div>
            ) : null}

            {/* 3. Passengers & flight */}
            {step === "flight" ? (
              <div className="space-y-6">
                <Group title="Passengers">
                  <ol className="space-y-2">
                    {values.passengers.map((name, index) => (
                      <li key={index} className="flex items-center gap-2">
                        <span className="w-5 shrink-0 text-right text-xs tabular-nums text-muted-foreground" aria-hidden="true">
                          {index + 1}
                        </span>
                        <Input
                          aria-label={`Passenger ${index + 1}`}
                          value={name}
                          maxLength={150}
                          placeholder="SURNAME/FIRST NAME"
                          aria-invalid={Boolean(err("passengers")) && !name.trim()}
                          onChange={(event) =>
                            set("passengers", values.passengers.map((current, i) => (i === index ? event.target.value : current)))
                          }
                        />
                        {values.passengers.length > 1 ? (
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon"
                            aria-label={`Remove passenger ${index + 1}`}
                            onClick={() => set("passengers", values.passengers.filter((_, i) => i !== index))}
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
                    onClick={() => set("passengers", [...values.passengers, ""])}
                  >
                    <Plus className="mr-1.5 size-3.5" />
                    Add passenger
                  </Button>
                  {err("passengers") ? <p className="mt-1 ml-7 text-xs text-destructive-text">{err("passengers")}</p> : null}
                </Group>

                <Group title="Flight">
                  <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                    <Field id="ticket-airline" label="Airline" required error={err("airline")}>
                      <SuggestInput
                        id="ticket-airline"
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
                        field="vendor"
                        value={values.vendor}
                        onValueChange={(value) => set("vendor", value)}
                        maxLength={150}
                        {...invalid("vendor")}
                      />
                    </Field>
                  </div>
                </Group>
              </div>
            ) : null}

            {/* 4. Pricing */}
            {step === "pricing" ? (
              <div className="space-y-6">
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
                      <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
                        <Field id="ticket-published_fare" label="Published fare (₦)" required error={err("published_fare")} hint="The airline's fare.">
                          {text("published_fare", { inputMode: "decimal" })}
                        </Field>
                        <Field id="ticket-net_commission" label="Net commission (₦)" required error={err("net_commission")} hint="After withholding tax.">
                          {text("net_commission", { inputMode: "decimal" })}
                        </Field>
                        <Field id="ticket-commission_given" label="Commission given (₦)" required error={err("commission_given")} hint="To the customer.">
                          {text("commission_given", { inputMode: "decimal" })}
                        </Field>
                      </div>
                      <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                        <Computed
                          label="Balance commission"
                          hint="Net commission − commission given: what the company keeps."
                          value={naira(f.balanceCommission)}
                          tone={f.balanceCommission !== null && f.balanceCommission < 0 ? "bad" : undefined}
                        />
                        <Computed label="Cost price" hint="Published fare − commission given." value={naira(f.costFromDiscount)} />
                      </div>
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      Turn this on when the airline gives a commission; the cost price is then worked out from it.
                    </p>
                  )}
                </Group>

                <Group title="Prices">
                  <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
                    <Field id="ticket-selling_price" label="Selling price (₦)" required error={err("selling_price")}>
                      {text("selling_price", { inputMode: "decimal" })}
                    </Field>
                    {f.discountUsed ? (
                      <Computed label="Cost price (₦)" value={naira(f.costFromDiscount)} />
                    ) : (
                      <Field id="ticket-cost_price" label="Cost price (₦)" required error={err("cost_price")}>
                        {text("cost_price", { inputMode: "decimal" })}
                      </Field>
                    )}
                    <Computed
                      label="Revenue"
                      value={naira(f.revenue)}
                      tone={f.revenue !== null && f.revenue < 0 ? "bad" : f.revenue === 0 ? "warn" : undefined}
                    />
                  </div>
                  {f.revenue === 0 ? (
                    <p className="mt-3 text-xs text-amber-800 dark:text-amber-200">
                      No profit on this transaction. You will be asked to confirm it before submitting.
                    </p>
                  ) : null}
                </Group>

                <Group
                  title="Amount in another currency"
                  aside={
                    f.foreignClient ? (
                      <span className="text-xs text-muted-foreground">
                        Required: {values.client?.name} is billed in {f.foreignCurrency}
                      </span>
                    ) : (
                      <Toggle checked={values.foreign} onChange={(value) => set("foreign", value)} label="Client pays in another currency" />
                    )
                  }
                >
                  {f.foreignClient || values.foreign ? (
                    <div className="space-y-3">
                      <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
                        <Field id="ticket-foreign_currency" label="Currency" required error={err("foreign_currency")}>
                          {f.foreignClient ? (
                            <p className="flex h-9 items-center rounded-md bg-muted/60 px-3 text-sm">{f.foreignCurrency}</p>
                          ) : (
                            <Select value={values.foreign_currency || undefined} onValueChange={(value) => set("foreign_currency", value)}>
                              <SelectTrigger id="ticket-foreign_currency" className="w-full" aria-invalid={Boolean(err("foreign_currency"))}>
                                <SelectValue placeholder="Choose" />
                              </SelectTrigger>
                              <SelectContent>
                                {FOREIGN_CURRENCIES.map((code) => (
                                  <SelectItem key={code} value={code}>
                                    {code}
                                  </SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          )}
                        </Field>
                        <Field
                          id="ticket-foreign_amount"
                          label={`Amount${f.foreignCurrency ? ` (${f.foreignCurrency})` : ""}`}
                          required
                          error={err("foreign_amount")}
                        >
                          {text("foreign_amount", { inputMode: "decimal" })}
                        </Field>
                        <Field id="ticket-exchange_rate" label={`Rate (₦ per ${f.foreignCurrency || "unit"})`} required error={err("exchange_rate")}>
                          {text("exchange_rate", { inputMode: "decimal" })}
                        </Field>
                      </div>
                      {f.converted !== null ? (
                        <p className={cn("text-xs tabular-nums", f.coverageShort ? "text-destructive-text" : "text-muted-foreground")}>
                          {f.foreignCurrency} {f.foreignAmount?.toLocaleString("en-NG")} × {f.rate?.toLocaleString("en-NG")} ={" "}
                          {naira(f.converted)}
                          {f.coverageShort && f.selling !== null
                            ? `: less than the selling price of ${naira(f.selling)}.`
                            : f.selling !== null
                              ? `: covers the selling price.`
                              : ""}
                        </p>
                      ) : null}
                    </div>
                  ) : (
                    <p className="text-sm text-muted-foreground">Only when the client pays in USD, AED, GBP or EUR.</p>
                  )}
                </Group>
              </div>
            ) : null}

            {/* 5. Payment */}
            {step === "settlement" ? (
              values.payment_type === "cash" ? (
                <div className="space-y-6">
                  <Group title="Amount received">
                    <Field
                      id="ticket-amount_paid"
                      label="Amount received from the client (₦)"
                      required
                      error={err("amount_paid")}
                      hint={f.selling !== null ? `At least the selling price of ${naira(f.selling)}.` : undefined}
                      className="max-w-sm"
                    >
                      {text("amount_paid", { inputMode: "decimal" })}
                    </Field>
                  </Group>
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
                      ],
                    },
                    {
                      title: "Passengers & flight",
                      step: "flight",
                      rows: [
                        ["Passengers", values.passengers.map((p) => p.trim()).filter(Boolean).join(", ")],
                        ["Airline", values.airline],
                        ["PNR", values.pnr.toUpperCase()],
                        ["Travel", [values.departure_date, values.return_date].filter(Boolean).map(day).join(" to ")],
                        ["Route", values.route.toUpperCase()],
                        ["Vendor", values.vendor],
                      ],
                    },
                    {
                      title: "Pricing",
                      step: "pricing",
                      rows: [
                        ...(f.discountUsed
                          ? ([
                              ["Published fare", naira(Number(values.published_fare.replace(/,/g, "")) || 0)],
                              ["Balance commission", naira(f.balanceCommission)],
                            ] as Array<[string, string]>)
                          : []),
                        ["Selling price", naira(f.selling)],
                        ["Cost price", naira(f.cost)],
                        ["Revenue", naira(f.revenue)],
                        ...(f.foreignClient || values.foreign
                          ? ([[`In ${f.foreignCurrency}`, `${f.foreignAmount ?? "—"} at ₦${f.rate ?? "—"}`]] as Array<[string, string]>)
                          : []),
                      ],
                    },
                    {
                      title: "Payment",
                      step: "settlement",
                      rows:
                        values.payment_type === "cash"
                          ? [
                              ["Amount received", naira(Number(values.amount_paid.replace(/,/g, "")) || null)],
                              ["Evidence", attached?.name ?? "—"],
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
                  <section key={section.title} className="border-t border-border pt-5 first:border-t-0 first:pt-0">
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

                {f.needsApproval ? (
                  <p className="flex gap-2 rounded-lg bg-amber-500/10 px-3 py-2.5 text-sm text-amber-900 dark:text-amber-100">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                    Over the credit limit: this goes for approval when you submit.
                  </p>
                ) : null}
                {f.revenue === 0 ? (
                  <label className="flex cursor-pointer items-start gap-2.5 rounded-lg bg-amber-500/10 px-3 py-2.5 text-sm text-amber-900 dark:text-amber-100">
                    <input
                      type="checkbox"
                      checked={values.confirm_zero_revenue}
                      onChange={(event) => set("confirm_zero_revenue", event.target.checked)}
                      aria-invalid={Boolean(err("confirm_zero_revenue"))}
                      className="mt-0.5 size-4 accent-[#0d47a1]"
                    />
                    <span>
                      There is no profit on this transaction (revenue ₦0.00). Submit it anyway.
                      {err("confirm_zero_revenue") ? (
                        <span className="mt-1 block text-xs text-destructive-text">{err("confirm_zero_revenue")}</span>
                      ) : null}
                    </span>
                  </label>
                ) : null}
              </div>
            ) : null}
          </div>

          {step !== "payment" ? (
            <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-4 sm:px-7">
              <Button type="button" variant="ghost" onClick={back} disabled={submitting}>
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
                        ? "Submitting…"
                        : "Checking…"
                    : f.needsApproval
                      ? "Submit for approval"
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
