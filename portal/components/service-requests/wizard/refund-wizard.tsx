"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { AlertTriangle, ArrowLeft, ArrowRight, Loader2, Pencil, Search } from "lucide-react";

import { CopyReference } from "@/components/service-requests/copy-reference";
import { RequestStatusBadge } from "@/components/service-requests/status-badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { MoneyInput } from "@/components/service-requests/money-input";
import { Textarea } from "@/components/ui/textarea";
import { fieldErrors, formatMoney } from "@/lib/api/clients";
import {
  checkRefund,
  fetchRefundInfo,
  fetchRequests,
  REFUND_METHOD_LABELS,
  SERVICES,
  submitRefund,
  describeProofs,
  uploadProofs,
  type RefundInfo,
  type ServiceRequestDetail,
  type ServiceRequestSummary,
  type WizardService,
} from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

import { EvidenceDrop } from "./evidence-drop";
import { Field, Group, Segmented } from "./parts";
import {
  NO_APPROVAL,
  REFUND_FIELD_STEP,
  REFUND_STEPS,
  amountOf,
  checkRefundStep,
  refundAmount,
  isCredit,
  methodOf,
  nairaOf,
  refundPayload,
  refundStepIndex as stepIndex,
  withOriginal,
  type Errors,
  type RefundStepId as StepId,
  type RefundValues,
} from "./refund-model";
import { ServiceCards } from "./service-cards";
import { Stepper } from "./stepper";
import { newToken } from "./ticket-wizard";

const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-GB", { dateStyle: "medium" });
const naira = (value: number | string | null) => (value === null ? "—" : formatMoney(value, "NGN"));

/** Steps that cannot be changed when changing a refund that was sent back. */
const LOCKED_WHEN_EDITING: StepId[] = ["service", "transaction"];

type Props = {
  initial: RefundValues;
  /** The step it opens on: the transaction when Refund was picked, the review when changing one. */
  startAt?: StepId;
  /** The refund being changed after Internal Control sent it back. Its transaction stays. */
  editing?: string | null;
  allowedServices?: string[];
  /** Another service picked on the first step: the other wizard takes over. */
  onChooseService?: (service: WizardService) => void;
  onSubmitted: (request: ServiceRequestDetail) => void;
};

export function RefundWizard({ initial, startAt, editing = null, allowedServices, onChooseService, onSubmitted }: Props) {
  const first: StepId = editing ? "review" : startAt ?? "service";
  const [values, setValues] = useState<RefundValues>(initial);
  const [step, setStep] = useState<StepId>(first);
  const [reached, setReached] = useState(stepIndex(first));
  const [errors, setErrors] = useState<Errors>({});
  const [submitting, setSubmitting] = useState(false);
  const [submitStage, setSubmitStage] = useState<"checking" | "uploading" | "saving">("checking");
  const [serverError, setServerError] = useState("");
  const submitted = useRef(false);
  // One per form, sent with every attempt, so a retry after a lost response returns the refund already made.
  const clientToken = useRef<string>(newToken());
  const heading = useRef<HTMLHeadingElement | null>(null);
  const top = useRef<HTMLDivElement | null>(null);

  const set = useCallback(<K extends keyof RefundValues>(field: K, value: RefundValues[K]) => {
    setValues((current) => ({ ...current, [field]: value }));
    setErrors((current) => {
      if (!current[field as string]) return current;
      const next = { ...current };
      delete next[field as string];
      return next;
    });
  }, []);

  // Steps are history entries, so the browser's Back button goes back a step.
  const go = useCallback((next: StepId, push = true) => {
    setStep(next);
    setErrors({});
    setReached((current) => Math.max(current, stepIndex(next)));
    if (push) {
      window.history.pushState({ ...window.history.state, refundStep: next }, "", `${window.location.pathname}${window.location.search}`);
    }
    window.requestAnimationFrame(() => {
      top.current?.scrollIntoView({ block: "start", behavior: "smooth" });
      heading.current?.focus({ preventScroll: true });
    });
  }, []);

  useEffect(() => {
    if (step !== "service" && !editing) {
      // Opened past the service step: put the service step behind it, so Back reaches it.
      window.history.replaceState({ ...window.history.state, refundStep: "service" }, "", window.location.href);
      window.history.pushState({ ...window.history.state, refundStep: step }, "", window.location.href);
    } else {
      window.history.replaceState({ ...window.history.state, refundStep: step }, "", window.location.href);
    }
    const onPop = (event: PopStateEvent) => {
      // An entry from before Refund was picked is the service step.
      const target = (event.state as { refundStep?: StepId } | null)?.refundStep ?? "service";
      go(target, false);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
    // Only once: the first entry is the step the wizard opened on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Leaving with a half-filled refund asks first.
  useEffect(() => {
    const dirty = (event: BeforeUnloadEvent) => {
      if (submitted.current || stepIndex(step) === 0) return;
      event.preventDefault();
    };
    window.addEventListener("beforeunload", dirty);
    return () => window.removeEventListener("beforeunload", dirty);
  }, [step]);

  function next() {
    const problems = checkRefundStep(step, values);
    if (Object.keys(problems).length) {
      setErrors(problems);
      window.requestAnimationFrame(() => document.querySelector<HTMLElement>("[aria-invalid='true']")?.focus());
      return;
    }
    go(REFUND_STEPS[stepIndex(step) + 1].id);
  }

  function back() {
    if (stepIndex(step) > 0) window.history.back();
  }

  async function submit() {
    for (const s of REFUND_STEPS) {
      const problems = checkRefundStep(s.id, values);
      if (Object.keys(problems).length) {
        go(s.id);
        setErrors(problems);
        return;
      }
    }
    setSubmitting(true);
    setServerError("");
    // Sent on a change too: a retry after a lost response gets the saved refund back.
    const token = clientToken.current;
    try {
      // 1. Check the whole refund first; new files are only described, not sent.
      const checked = await checkRefund(
        refundPayload(values, describeProofs(values.proofs), describeProofs(values.approval_files), token),
        editing ?? undefined,
      );
      if ("id" in checked) {
        // Already submitted by an earlier attempt whose response never arrived.
        submitted.current = true;
        onSubmitted(checked);
        return;
      }
      // 2. Only now upload the chosen files, each kept so a retry does not upload it again.
      if ([...values.approval_files, ...values.proofs].some((item) => !item.kept)) setSubmitStage("uploading");
      const approval = await uploadProofs(values.approval_files, (id, evidence) =>
        setValues((current) => ({
          ...current,
          approval_files: current.approval_files.map((item) => (item.id === id ? { ...item, file: null, kept: evidence } : item)),
        })),
      );
      const uploaded = await uploadProofs(values.proofs, (id, evidence) =>
        setValues((current) => ({
          ...current,
          proofs: current.proofs.map((item) => (item.id === id ? { ...item, file: null, kept: evidence } : item)),
        })),
      );
      // 3. Save.
      setSubmitStage("saving");
      const saved = await submitRefund(refundPayload(values, uploaded, approval, token), editing ?? undefined);
      submitted.current = true;
      onSubmitted(saved);
    } catch (error) {
      const byField = fieldErrors(error);
      const fields = Object.keys(byField);
      if (fields.length) {
        const target = REFUND_STEPS.find((s) => fields.some((field) => REFUND_FIELD_STEP[field] === s.id))?.id ?? "review";
        go(target);
        setErrors(byField);
        setServerError(
          editing
            ? "The changes were not saved. Correct the fields marked in red and continue."
            : "The refund was not submitted. Correct the fields marked in red and continue.",
        );
      } else {
        setServerError(
          error instanceof Error && !("isAxiosError" in error)
            ? error.message
            : extractApiErrorMessage(error, editing ? "The changes could not be saved. Try again." : "The refund could not be submitted. Try again."),
        );
      }
    } finally {
      setSubmitting(false);
      setSubmitStage("checking");
    }
  }

  const info = values.info;
  const credit = isCredit(values);
  const method = methodOf(values);
  const unit = info?.currency || "₦";
  const typed = (value: string) => {
    const amount = amountOf(value);
    if (amount === null) return "";
    return info?.currency ? formatMoney(amount, info.currency) : naira(amount);
  };
  const inNaira = nairaOf(values);
  const amount = refundAmount(values);
  const invalid = (field: string) => ({
    "aria-invalid": Boolean(errors[field]),
    "aria-describedby": errors[field] ? `refund-${field}-error` : undefined,
    className: cn(errors[field] && "border-destructive"),
  });
  const text = (field: "payee_name" | "payment_purpose" | "bank_name" | "account_name", maxLength: number) => (
    <Input
      id={`refund-${field}`}
      value={values[field]}
      maxLength={maxLength}
      onChange={(event) => set(field, event.target.value)}
      {...invalid(field)}
    />
  );
  const money = (field: "vendor_refund" | "service_charge") => (
    <MoneyInput id={`refund-${field}`} value={values[field]} onValueChange={(value) => set(field, value)} {...invalid(field)} />
  );

  const intro: Record<StepId, string> = {
    service: "What is the request for?",
    transaction: "The transaction the client is refunded on. Only one that went through can be refunded.",
    details: "Who is paid, and why.",
    approval: "A refund goes ahead only once the client has approved it. Attach the document that shows it.",
    amount: `The charges, in ${info?.currency || "Naira"}, as on the airline's or vendor's notice. The amount to refund is worked out from them.`,
    method: credit
      ? "A credit note comes off what the client owes; a transfer is paid to their account."
      : "A cash client is refunded by transfer to their account.",
    document: credit
      ? "Proof the client paid us. Optional for credit clients: attach it if the client has paid. It is uploaded only when you submit."
      : "Proof the client paid us. It is uploaded only when you submit.",
    review: "Check everything once more. Each section can be changed.",
  };

  return (
    <div ref={top} className="scroll-mt-4 space-y-6">
      <Stepper steps={[...REFUND_STEPS]} current={step} reached={reached} locked={editing ? LOCKED_WHEN_EDITING : undefined} onGo={(target) => go(target)} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start">
        <div className="min-w-0 rounded-xl border border-border bg-card shadow-[0_1px_3px_rgba(9,9,11,0.05),0_8px_24px_-12px_rgba(9,9,11,0.08)]">
          <div className="border-b border-border px-5 py-4 sm:px-7 sm:py-5">
            <p className="text-xs font-medium text-muted-foreground tabular-nums">
              Step {stepIndex(step) + 1} of {REFUND_STEPS.length}
            </p>
            <h2 ref={heading} tabIndex={-1} className="mt-0.5 text-lg font-semibold tracking-tight text-foreground outline-none">
              {REFUND_STEPS[stepIndex(step)].label}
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
              <ServiceCards
                allowed={allowedServices}
                chosen="refund"
                onPick={(picked) => {
                  if (picked === "refund") go("transaction");
                  else onChooseService?.(picked);
                }}
              />
            ) : null}

            {/* 2. The transaction refunded */}
            {step === "transaction" ? (
              info ? (
                <div className="space-y-4">
                  <OriginalCard info={info} onChange={editing ? undefined : () => set("info", null)} />
                  {errors.original_id ? (
                    <p id="refund-original_id-error" className="text-sm text-destructive-text">
                      {errors.original_id}
                    </p>
                  ) : null}
                </div>
              ) : (
                <FindTransaction
                  error={errors.original_id}
                  onPicked={(picked) => {
                    setValues((current) => withOriginal(current, picked));
                    setErrors({});
                  }}
                />
              )
            ) : null}

            {/* 3. Payee, reason and approval */}
            {step === "details" ? (
              <div className="space-y-6">
                <Group title="Payee">
                  <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                    <Field id="refund-payee_name" label="Payee name" required error={errors.payee_name}>
                      {text("payee_name", 200)}
                    </Field>
                    <Field id="refund-payment_purpose" label="Payment purpose" required error={errors.payment_purpose}>
                      {text("payment_purpose", 300)}
                    </Field>
                  </div>
                </Group>
                <Group title="Reason">
                  <Field id="refund-reason" label="Reason" required error={errors.reason}>
                    <Textarea
                      id="refund-reason"
                      value={values.reason}
                      maxLength={1000}
                      rows={3}
                      onChange={(event) => set("reason", event.target.value)}
                      {...invalid("reason")}
                    />
                  </Field>
                </Group>
              </div>
            ) : null}

            {/* 4. Client approval, then its document */}
            {step === "approval" ? (
              <div className="space-y-6">
                <div className="space-y-1.5">
                  <p className="text-sm font-medium">
                    Client approval obtained <span className="text-destructive-text">*</span>
                  </p>
                  <Segmented
                    name="Client approval obtained"
                    value={values.client_approval}
                    options={[
                      { value: "yes", label: "Yes" },
                      { value: "no", label: "No" },
                    ]}
                    onChange={(value) => set("client_approval", value)}
                  />
                  {values.client_approval === "no" ? (
                    <p role="alert" className="mt-2 flex gap-2 rounded-lg bg-[#dc2626]/[0.06] px-3 py-2.5 text-sm text-destructive-text">
                      <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                      {NO_APPROVAL}
                    </p>
                  ) : errors.client_approval ? (
                    <p className="text-xs text-destructive-text">{errors.client_approval}</p>
                  ) : null}
                </div>
                {values.client_approval === "yes" ? (
                  <div>
                    <EvidenceDrop
                      files={values.approval_files}
                      onChange={(files) => set("approval_files", files)}
                      label="Client approval document"
                      prompt="Drop the client approval document here"
                      error={errors.client_approval_files}
                      onError={(message) => setErrors((current) => ({ ...current, client_approval_files: message }))}
                    />
                    {errors.client_approval_files ? (
                      <p id="refund-client_approval_files-error" className="mt-2 text-xs text-destructive-text">
                        {errors.client_approval_files}
                      </p>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}

            {/* 5. The charges, then the amount worked out from them */}
            {step === "amount" ? (
              <div className="space-y-6">
                <Group title="Charges">
                  <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
                    <Field id="refund-vendor_refund" label={`Airline / vendor refund (${unit})`} required error={errors.vendor_refund}>
                      {money("vendor_refund")}
                    </Field>
                    <Field
                      id="refund-service_charge"
                      label={`Service charge (${unit})`}
                      required
                      error={errors.service_charge}
                      hint="Enter 0 if there is none."
                    >
                      {money("service_charge")}
                    </Field>
                  </div>
                </Group>
                <div className="max-w-sm rounded-lg bg-muted/60 px-4 py-3" aria-live="polite">
                  <p className="text-xs text-muted-foreground">Amount to refund (airline / vendor refund less service charge)</p>
                  <p className="mt-1 text-xl font-semibold tabular-nums text-foreground">
                    {amount === null ? "—" : info?.currency ? formatMoney(amount, info.currency) : naira(amount)}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {inNaira !== null
                      ? `= ${naira(inNaira)} at ₦${Number(info?.original.pricing_rate).toLocaleString("en-NG")} per ${info?.currency}.`
                      : info
                        ? `At most ${formatMoney(info.refundable, info.compared_in)}.`
                        : null}
                  </p>
                  {errors.amount ? (
                    <p id="refund-amount-error" className="mt-1 text-xs text-destructive-text">
                      {errors.amount}
                    </p>
                  ) : null}
                </div>
              </div>
            ) : null}

            {/* 6. Credit note or transfer */}
            {step === "method" ? (
              <div className="space-y-6">
                {credit ? (
                  <div className="space-y-1.5">
                    <Segmented
                      name="Refund by"
                      value={values.method}
                      options={[
                        { value: "credit_note", label: "Credit note" },
                        { value: "transfer", label: "Transfer" },
                      ]}
                      onChange={(value) => set("method", value)}
                    />
                    {values.method ? (
                      <p className="text-xs text-muted-foreground">
                        {values.method === "credit_note"
                          ? `Once the ED approves, the amount comes off what ${info?.original.client_name} owes${
                              info?.client_owes ? ` (${formatMoney(info.client_owes.amount, info.client_owes.currency)} now)` : ""
                            }.`
                          : "Once the ED approves and the head of Operations reviews it, Tourism Accounts transfers it to the account below."}
                      </p>
                    ) : null}
                    {errors.method ? <p className="text-xs text-destructive-text">{errors.method}</p> : null}
                  </div>
                ) : null}
                {method === "transfer" ? (
                  <Group title="Recipient account">
                    <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
                      <Field id="refund-bank_name" label="Bank" required error={errors.bank_name}>
                        {text("bank_name", 100)}
                      </Field>
                      <Field id="refund-account_number" label="Account number" required error={errors.account_number}>
                        <Input
                          id="refund-account_number"
                          value={values.account_number}
                          inputMode="numeric"
                          maxLength={10}
                          onChange={(event) => set("account_number", event.target.value.replace(/\D/g, ""))}
                          {...invalid("account_number")}
                          className={cn("font-mono tracking-wide", invalid("account_number").className)}
                        />
                      </Field>
                      <Field id="refund-account_name" label="Account name" required error={errors.account_name}>
                        {text("account_name", 200)}
                      </Field>
                    </div>
                  </Group>
                ) : null}
              </div>
            ) : null}

            {/* 7. Payment evidence */}
            {step === "document" ? (
              <div>
                <EvidenceDrop
                  files={values.proofs}
                  onChange={(proofs) => set("proofs", proofs)}
                  label={credit ? "Payment evidence (optional)" : "Payment evidence"}
                  prompt="Drop the payment evidence here"
                  error={errors.evidence}
                  onError={(message) => setErrors((current) => ({ ...current, evidence: message }))}
                />
                {errors.evidence ? (
                  <p id="refund-evidence-error" className="mt-2 text-xs text-destructive-text">
                    {errors.evidence}
                  </p>
                ) : null}
              </div>
            ) : null}

            {/* 8. Review */}
            {step === "review" ? (
              <div className="space-y-6">
                {(
                  [
                    {
                      title: "Transaction",
                      step: "transaction",
                      rows: info
                        ? [
                            ["Reference", info.original.reference],
                            ["Service", SERVICES[info.original.service].label],
                            ["Client", `${info.original.client_name} · ${credit ? "Credit" : "Cash"}`],
                            ["Can still be refunded", formatMoney(info.refundable, info.compared_in)],
                          ]
                        : [],
                    },
                    {
                      title: "Refund details",
                      step: "details",
                      rows: [
                        ["Payee", values.payee_name],
                        ["Payment purpose", values.payment_purpose],
                        ["Reason", values.reason],
                      ],
                    },
                    {
                      title: "Client approval",
                      step: "approval",
                      rows: [
                        ["Client approval obtained", values.client_approval === "yes" ? "Yes" : values.client_approval === "no" ? "No" : ""],
                        [values.approval_files.length > 1 ? "Documents" : "Document", values.approval_files.map((item) => item.name).join(", ")],
                      ],
                    },
                    {
                      title: "Amount",
                      step: "amount",
                      rows: [
                        ["Airline / vendor refund", typed(values.vendor_refund)],
                        ["Service charge", typed(values.service_charge)],
                        ["Amount to refund", amount === null ? "" : inNaira !== null ? `${typed(String(amount))} (${naira(inNaira)})` : typed(String(amount))],
                      ],
                    },
                    {
                      title: "Refund method",
                      step: "method",
                      rows: [
                        ["Refund by", method ? REFUND_METHOD_LABELS[method] : ""],
                        ...(method === "transfer"
                          ? ([
                              ["Bank", values.bank_name],
                              ["Account", `${values.account_number} · ${values.account_name}`],
                            ] as Array<[string, string]>)
                          : []),
                      ],
                    },
                    {
                      title: "Payment evidence",
                      step: "document",
                      rows: [[values.proofs.length > 1 ? "Files" : "File", values.proofs.map((item) => item.name).join(", ") || (credit ? "None (optional for credit clients)" : "")]],
                    },
                  ] as Array<{ title: string; step: StepId; rows: Array<[string, string]> }>
                ).map((section) => (
                  <section key={section.step} className="border-t border-border pt-5 first:border-t-0 first:pt-0">
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <h3 className="text-sm font-semibold text-foreground">{section.title}</h3>
                      {editing && LOCKED_WHEN_EDITING.includes(section.step) ? null : (
                        <Button type="button" variant="ghost" size="sm" onClick={() => go(section.step)} aria-label={`Change ${section.title}`}>
                          <Pencil className="mr-1.5 size-3.5" />
                          Change
                        </Button>
                      )}
                    </div>
                    <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
                      {section.rows.map(([label, value]) => (
                        <div key={label} className="min-w-0">
                          <dt className="text-xs text-muted-foreground">{label}</dt>
                          <dd className="mt-0.5 whitespace-pre-wrap break-words text-sm text-foreground">{value || "—"}</dd>
                        </div>
                      ))}
                    </dl>
                  </section>
                ))}
                <p className="flex gap-2 rounded-lg bg-amber-500/10 px-3 py-2.5 text-sm text-amber-900 dark:text-amber-100">
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  {editing
                    ? "It starts again at the head of Operations' review, then a first approval, Internal Control and the ED."
                    : "The head of Operations reviews it, a first approver approves it, Internal Control checks it, then the ED approves it."}
                </p>
              </div>
            ) : null}
          </div>

          {step !== "service" ? (
            <div className="flex items-center justify-between gap-3 border-t border-border px-5 py-4 sm:px-7">
              <Button
                type="button"
                variant="ghost"
                onClick={back}
                disabled={submitting || (Boolean(editing) && stepIndex(step) <= stepIndex("details"))}
              >
                <ArrowLeft className="mr-1.5 size-4" />
                Back
              </Button>
              {step === "review" ? (
                <Button type="button" onClick={submit} disabled={submitting} className="min-w-40 bg-[#0d47a1] text-white hover:bg-[#0a3880]">
                  {submitting ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
                  {submitting
                    ? submitStage === "uploading"
                      ? "Uploading files…"
                      : submitStage === "saving"
                        ? editing
                          ? "Saving…"
                          : "Submitting…"
                        : "Checking…"
                    : editing
                      ? "Resubmit for approval"
                      : "Submit for approval"}
                </Button>
              ) : (
                <Button
                  type="button"
                  onClick={next}
                  disabled={(step === "transaction" && !info) || (step === "approval" && values.client_approval === "no")}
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

        <RefundRail values={values} />
      </div>
    </div>
  );
}

/** Finds the transaction to refund by its reference, PNR or client. */
function FindTransaction({ error, onPicked }: { error?: string; onPicked: (info: RefundInfo) => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ServiceRequestSummary[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState("");

  async function find(event: React.FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setBusy("search");
    setProblem("");
    try {
      const page = await fetchRequests({ search: query.trim(), page: 1 });
      setResults(page.results.filter((row) => row.service !== "refund"));
    } catch (err) {
      setProblem(extractApiErrorMessage(err, "The search did not work. Try again."));
    } finally {
      setBusy(null);
    }
  }

  async function pick(id: string) {
    setBusy(id);
    setProblem("");
    try {
      onPicked(await fetchRefundInfo(id));
    } catch (err) {
      setProblem(extractApiErrorMessage(err, "The transaction could not be loaded. Try again."));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div>
      <form onSubmit={find} className="flex max-w-xl gap-2">
        <Input
          aria-label="Reference, PNR or client"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Reference, PNR or client"
          aria-invalid={Boolean(error)}
        />
        <Button type="submit" variant="outline" disabled={busy !== null}>
          {busy === "search" ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <Search className="mr-1.5 size-4" />}
          Find
        </Button>
      </form>
      {error || problem ? <p className="mt-3 text-sm text-destructive-text">{problem || error}</p> : null}
      {results ? (
        results.length ? (
          <ul className="mt-4 space-y-2">
            {results.map((row) => (
              <li
                key={row.id}
                className="relative flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border px-3 py-2.5 transition-colors hover:bg-muted/40"
              >
                {/* The whole row picks it; the copy button sits above. */}
                <button
                  type="button"
                  onClick={() => pick(row.id)}
                  disabled={busy !== null}
                  aria-label={`Refund ${row.reference}`}
                  className="absolute inset-0 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-wait"
                />
                <span className="min-w-0">
                  <CopyReference reference={row.reference} className="relative text-sm text-foreground" />
                  <span className="block truncate text-xs text-muted-foreground">{row.title}</span>
                </span>
                {busy === row.id ? <Loader2 className="size-4 animate-spin" /> : <RequestStatusBadge status={row.status} stage={row.approval_stage} />}
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-4 text-sm text-muted-foreground">No transaction matches that.</p>
        )
      ) : null}
    </div>
  );
}

/** The transaction refunded, with what was paid and what is left to refund. */
function OriginalCard({ info, onChange }: { info: RefundInfo; onChange?: () => void }) {
  const original = info.original;
  const compared = info.compared_in;
  return (
    <section className="rounded-lg border border-border p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <CopyReference reference={original.reference} className="text-sm font-semibold text-foreground" />
          <p className="mt-0.5 text-sm text-foreground break-words">{original.title}</p>
        </div>
        {onChange ? (
          <Button type="button" variant="ghost" size="sm" onClick={onChange}>
            Choose another
          </Button>
        ) : null}
      </div>
      <dl className="mt-4 grid gap-x-6 gap-y-4 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-xs text-muted-foreground">Service</dt>
          <dd>{SERVICES[original.service].label}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Client</dt>
          <dd className="break-words">
            {original.client_name} · {original.payment_type === "credit" ? "Credit" : "Cash"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Date of initial payment</dt>
          <dd>{day(original.first_paid_on)}</dd>
        </div>
        {original.pnr ? (
          <div>
            <dt className="text-xs text-muted-foreground">PNR</dt>
            <dd className="font-mono tracking-wide">{original.pnr}</dd>
          </div>
        ) : null}
        <div>
          <dt className="text-xs text-muted-foreground">Original value</dt>
          <dd className="tabular-nums">
            {original.pricing_currency && original.foreign_selling_price !== null
              ? `${formatMoney(original.foreign_selling_price, original.pricing_currency)} · ${naira(original.selling_price)}`
              : naira(original.selling_price)}
          </dd>
        </div>
      </dl>
      <dl className="mt-4 grid gap-3 border-t border-border pt-4 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-xs text-muted-foreground">{original.payment_type === "credit" ? "Charged to credit" : "Paid by the client"}</dt>
          <dd className="tabular-nums">{formatMoney(info.paid, compared)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Already refunded or being refunded</dt>
          <dd className="tabular-nums">{formatMoney(info.refunded, compared)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Can still be refunded</dt>
          <dd className="font-semibold tabular-nums">{formatMoney(info.refundable, compared)}</dd>
        </div>
      </dl>
    </section>
  );
}

/** The refund as it stands, beside every step: its title, the amount, then the rest. */
function RefundRail({ values }: { values: RefundValues }) {
  const info = values.info;
  const amount = refundAmount(values);
  const inNaira = nairaOf(values);
  const nairaAmount = info?.currency ? inNaira : amount;
  const method = methodOf(values);
  const party = info ? `${info.original.client_name}_${info.original.reference}` : "";
  const title = nairaAmount !== null ? `₦${nairaAmount.toLocaleString("en-NG", { maximumFractionDigits: 2 })}` : "…";
  const rows: Array<[string, string]> = [
    ["Service", "Refund"],
    ["Refund of", info?.original.reference ?? "—"],
    ["Client", info?.original.client_name ?? "—"],
    ["Payment", info ? (info.original.payment_type === "credit" ? "Credit" : "Cash") : "—"],
    ["Refund by", method ? REFUND_METHOD_LABELS[method] : "—"],
    ["Payee", values.payee_name.trim() || "—"],
  ];
  return (
    <aside
      aria-label="Refund summary"
      className="overflow-hidden rounded-xl border border-border bg-card shadow-[0_1px_3px_rgba(9,9,11,0.06),0_12px_32px_-16px_rgba(13,71,161,0.35)] lg:sticky lg:top-4"
    >
      <div className="bg-[#0d47a1] px-5 py-4 text-white">
        <p className="text-xs text-white/75">This request will read</p>
        <p className="mt-1 break-words text-sm font-semibold leading-5 [overflow-wrap:anywhere]">
          [REFUND] Client: [{party || "…"} | Amount: {title}]
        </p>
      </div>
      <div className="px-5 pt-5 pb-4">
        <p className="text-xs font-medium text-muted-foreground">Amount to refund</p>
        <p className="mt-1 text-[1.75rem] font-bold leading-none tracking-tight tabular-nums text-foreground">
          {amount === null ? "—" : info?.currency ? formatMoney(amount, info.currency) : naira(amount)}
        </p>
        {info?.currency && inNaira !== null ? (
          <p className="mt-1.5 text-xs tabular-nums text-muted-foreground">
            {naira(inNaira)} at ₦{Number(info.original.pricing_rate).toLocaleString("en-NG", { maximumFractionDigits: 6 })}
          </p>
        ) : null}
        {info ? (
          <dl className="mt-4 grid grid-cols-2 gap-2.5">
            <div className="rounded-lg bg-muted/60 px-3 py-2.5">
              <dt className="text-xs text-muted-foreground">{info.original.payment_type === "credit" ? "Charged" : "Paid"}</dt>
              <dd className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">{formatMoney(info.paid, info.compared_in)}</dd>
            </div>
            <div className="rounded-lg bg-muted/60 px-3 py-2.5">
              <dt className="text-xs text-muted-foreground">Can be refunded</dt>
              <dd className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">{formatMoney(info.refundable, info.compared_in)}</dd>
            </div>
          </dl>
        ) : null}
      </div>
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
