"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, Loader2, Search } from "lucide-react";
import { toast } from "sonner";

import { EvidenceDrop } from "@/components/service-requests/wizard/evidence-drop";
import { Field, Group, Segmented } from "@/components/service-requests/wizard/parts";
import { newToken } from "@/components/service-requests/wizard/ticket-wizard";
import { RequestStatusBadge } from "@/components/service-requests/status-badge";
import { PageErrorCard } from "@/components/page-error-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { fieldErrors, formatMoney } from "@/lib/api/clients";
import {
  checkRefund,
  fetchRefundInfo,
  fetchRequest,
  fetchRequests,
  SERVICES,
  submitRefund,
  uploadEvidence,
  type Evidence,
  type RefundInfo,
  type RefundMethod,
  type RefundPayload,
  type ServiceRequestSummary,
} from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

type Errors = Record<string, string>;

type Values = {
  payee_name: string;
  payment_purpose: string;
  amount: string;
  vendor_refund: string;
  cancellation_charge: string;
  service_charge: string;
  reason: string;
  client_approval: "" | "yes" | "no";
  method: "" | RefundMethod;
  bank_name: string;
  account_number: string;
  account_name: string;
};

const EMPTY: Values = {
  payee_name: "",
  payment_purpose: "",
  amount: "",
  vendor_refund: "",
  cancellation_charge: "",
  service_charge: "",
  reason: "",
  client_approval: "",
  method: "",
  bank_name: "",
  account_number: "",
  account_name: "",
};

const plain = (value: string) => value.replace(/,/g, "").trim();
const optional = (value: string) => (plain(value) ? plain(value) : null);
const day = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });

/** Finds the transaction to refund by its reference, PNR or client. */
function FindTransaction({ onPick }: { onPick: (id: string) => void }) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<ServiceRequestSummary[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function find(event: React.FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setBusy(true);
    setError("");
    try {
      const page = await fetchRequests({ search: query.trim(), page: 1 });
      setResults(page.results.filter((row) => row.service !== "refund"));
    } catch (err) {
      setError(extractApiErrorMessage(err, "The search did not work. Try again."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rounded-xl border border-border bg-card p-5 shadow-xs sm:p-6">
      <h2 className="text-sm font-semibold text-foreground">Which transaction is refunded?</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        Search by reference, PNR or client. Only a transaction that went through can be refunded.
      </p>
      <form onSubmit={find} className="mt-4 flex max-w-xl gap-2">
        <Input
          aria-label="Reference, PNR or client"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="TKT-0042, ABC123 or a client"
        />
        <Button type="submit" variant="outline" disabled={busy}>
          {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <Search className="mr-1.5 size-4" />}
          Find
        </Button>
      </form>
      {error ? <p className="mt-3 text-sm text-destructive-text">{error}</p> : null}
      {results ? (
        results.length ? (
          <ul className="mt-4 space-y-2">
            {results.map((row) => (
              <li key={row.id}>
                <button
                  type="button"
                  onClick={() => onPick(row.id)}
                  className="flex w-full flex-wrap items-center justify-between gap-2 rounded-lg border border-border px-3 py-2.5 text-left transition-colors hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <span className="min-w-0">
                    <span className="block font-mono text-sm text-foreground">{row.reference}</span>
                    <span className="block truncate text-xs text-muted-foreground">{row.title}</span>
                  </span>
                  <RequestStatusBadge status={row.status} stage={row.approval_stage} />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-4 text-sm text-muted-foreground">No transaction matches that.</p>
        )
      ) : null}
    </section>
  );
}

/** The transaction refunded, with what was paid and what is left to refund. */
function OriginalCard({ info, onChange }: { info: RefundInfo; onChange?: () => void }) {
  const original = info.original;
  const compared = info.compared_in;
  return (
    <section className="rounded-xl border border-border bg-card p-5 shadow-xs sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-xs text-muted-foreground">Refund of</p>
          <p className="font-mono text-sm font-semibold text-foreground">{original.reference}</p>
          <p className="mt-0.5 text-sm text-foreground break-words">{original.title}</p>
        </div>
        {onChange ? (
          <Button variant="ghost" size="sm" onClick={onChange}>
            Choose another
          </Button>
        ) : null}
      </div>
      <dl className="mt-4 grid gap-x-6 gap-y-4 text-sm sm:grid-cols-2 xl:grid-cols-4">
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
              ? `${formatMoney(original.foreign_selling_price, original.pricing_currency)} · ${formatMoney(original.selling_price)}`
              : formatMoney(original.selling_price)}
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
      {info.refusal ? <p className="mt-4 text-sm text-destructive-text">{info.refusal}</p> : null}
    </section>
  );
}

function RefundForm({
  info,
  editing,
  initial,
  kept,
  onSubmitted,
}: {
  info: RefundInfo;
  editing: string | null;
  initial: Values;
  kept: Evidence | null;
  onSubmitted: (id: string, reference: string) => void;
}) {
  const [values, setValues] = useState<Values>(initial);
  const [file, setFile] = useState<File | null>(null);
  const [evidence, setEvidence] = useState<Evidence | null>(kept);
  const [errors, setErrors] = useState<Errors>({});
  const [stage, setStage] = useState<"" | "checking" | "uploading" | "saving">("");
  const token = useRef(newToken());
  const original = info.original;
  const credit = original.payment_type === "credit";
  const currency = info.currency;
  const unit = currency || "₦";
  const method: "" | RefundMethod = credit ? values.method : "transfer";
  const amountNumber = Number(plain(values.amount));
  const inNaira =
    currency && original.pricing_rate && plain(values.amount) && Number.isFinite(amountNumber)
      ? amountNumber * Number(original.pricing_rate)
      : null;

  const set = <K extends keyof Values>(field: K, value: Values[K]) => {
    setValues((current) => ({ ...current, [field]: value }));
    setErrors((current) => ({ ...current, [field]: "" }));
  };

  function check(): Errors {
    const problems: Errors = {};
    if (!values.payee_name.trim()) problems.payee_name = "Enter the payee.";
    if (!values.payment_purpose.trim()) problems.payment_purpose = "Enter the payment purpose.";
    if (!plain(values.amount)) problems.amount = "Enter the amount to refund.";
    else if (!Number.isFinite(amountNumber) || amountNumber <= 0) problems.amount = "The amount must be more than 0.";
    for (const field of ["vendor_refund", "cancellation_charge", "service_charge"] as const) {
      const value = plain(values[field]);
      if (value && (!Number.isFinite(Number(value)) || Number(value) < 0)) problems[field] = "Enter an amount of 0 or more.";
    }
    if (!values.reason.trim()) problems.reason = "Say why the client is refunded.";
    if (!values.client_approval) problems.client_approval = "Say whether the client approved this refund.";
    if (credit && !values.method) problems.method = "Choose a credit note or a transfer.";
    if (method === "transfer") {
      if (!values.bank_name.trim()) problems.bank_name = "Enter the bank.";
      if (!/^\d{10}$/.test(values.account_number.trim())) problems.account_number = "Enter the 10-digit account number.";
      if (!values.account_name.trim()) problems.account_name = "Enter the account name.";
    }
    if (!file && !evidence) problems.evidence = "Attach the supporting document (an image or a PDF).";
    return problems;
  }

  function payload(attached: Evidence): RefundPayload {
    return {
      original_id: original.id,
      payee_name: values.payee_name.trim(),
      payment_purpose: values.payment_purpose.trim(),
      amount: plain(values.amount),
      vendor_refund: optional(values.vendor_refund),
      cancellation_charge: optional(values.cancellation_charge),
      service_charge: optional(values.service_charge),
      reason: values.reason.trim(),
      client_approval: values.client_approval === "" ? null : values.client_approval === "yes",
      method,
      bank_name: method === "transfer" ? values.bank_name.trim() : "",
      account_number: method === "transfer" ? values.account_number.trim() : "",
      account_name: method === "transfer" ? values.account_name.trim() : "",
      evidence: attached,
      client_token: editing ? undefined : token.current,
    };
  }

  async function submit() {
    const problems = check();
    setErrors(problems);
    if (Object.values(problems).some(Boolean)) return;
    try {
      // 1. Check the whole form; a new file is only described, not sent.
      setStage("checking");
      const described: Evidence = file
        ? { object_key: "", file_name: file.name, content_type: file.type, size: file.size }
        : evidence!;
      const checked = await checkRefund(payload(described), editing ?? undefined);
      if ("id" in checked) {
        // Already submitted by an earlier attempt whose response never arrived.
        onSubmitted(checked.id, checked.reference);
        return;
      }
      // 2. Only now upload the chosen file, kept so a retry does not upload it again.
      let attached = evidence!;
      if (file) {
        setStage("uploading");
        attached = await uploadEvidence(file);
        setEvidence(attached);
        setFile(null);
      }
      // 3. Save.
      setStage("saving");
      const saved = await submitRefund(payload(attached), editing ?? undefined);
      onSubmitted(saved.id, saved.reference);
    } catch (error) {
      const byField = fieldErrors(error);
      if (Object.keys(byField).length) setErrors(byField);
      else setErrors({ form: extractApiErrorMessage(error, "The refund was not sent. Try again.") });
    } finally {
      setStage("");
    }
  }

  const busy = stage !== "";
  const attached = file
    ? { name: file.name, type: file.type, size: file.size, kept: false }
    : evidence
      ? { name: evidence.file_name, type: evidence.content_type, size: evidence.size, kept: true }
      : null;
  const money = (field: "amount" | "vendor_refund" | "cancellation_charge" | "service_charge", label: string, required = false, hint?: string) => (
    <Field id={`refund-${field}`} label={`${label} (${unit})`} required={required} error={errors[field]} hint={hint}>
      <Input
        id={`refund-${field}`}
        value={values[field]}
        inputMode="decimal"
        onChange={(event) => set(field, event.target.value)}
        aria-invalid={Boolean(errors[field])}
        className={cn(errors[field] && "border-destructive")}
      />
    </Field>
  );

  return (
    <section className="space-y-6 rounded-xl border border-border bg-card p-5 shadow-xs sm:p-6">
      <Group title="Payee">
        <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
          <Field id="refund-payee_name" label="Payee name" required error={errors.payee_name}>
            <Input
              id="refund-payee_name"
              value={values.payee_name}
              maxLength={200}
              onChange={(event) => set("payee_name", event.target.value)}
              aria-invalid={Boolean(errors.payee_name)}
            />
          </Field>
          <Field id="refund-payment_purpose" label="Payment purpose" required error={errors.payment_purpose}>
            <Input
              id="refund-payment_purpose"
              value={values.payment_purpose}
              maxLength={300}
              onChange={(event) => set("payment_purpose", event.target.value)}
              aria-invalid={Boolean(errors.payment_purpose)}
            />
          </Field>
        </div>
      </Group>

      <Group title="Figures">
        <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
          {money(
            "amount",
            "Amount to refund",
            true,
            inNaira !== null
              ? `= ${formatMoney(inNaira)} at ₦${Number(original.pricing_rate).toLocaleString("en-NG")} per ${currency}.`
              : `At most ${formatMoney(info.refundable, info.compared_in)}.`,
          )}
          {money("vendor_refund", "Airline / vendor refund")}
          {money("cancellation_charge", "Cancellation charge")}
          {money("service_charge", "Service charge")}
        </div>
      </Group>

      <Group title="Reason and approval">
        <div className="space-y-5">
          <Field id="refund-reason" label="Reason" required error={errors.reason}>
            <Textarea
              id="refund-reason"
              value={values.reason}
              maxLength={1000}
              rows={3}
              onChange={(event) => set("reason", event.target.value)}
              aria-invalid={Boolean(errors.reason)}
            />
          </Field>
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
            {errors.client_approval ? <p className="text-xs text-destructive-text">{errors.client_approval}</p> : null}
          </div>
        </div>
      </Group>

      <Group title="How it is refunded">
        <div className="space-y-5">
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
              <p className="text-xs text-muted-foreground">
                {values.method === "credit_note"
                  ? `Once the ED approves, the amount comes off what ${original.client_name} owes${
                      info.client_owes ? ` (${formatMoney(info.client_owes.amount, info.client_owes.currency)} now)` : ""
                    }.`
                  : values.method === "transfer"
                    ? "Once the ED approves, Tourism Accounts transfers it to the account below."
                    : "A credit note comes off what the client owes; a transfer is paid to their account."}
              </p>
              {errors.method ? <p className="text-xs text-destructive-text">{errors.method}</p> : null}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              A cash client is refunded by transfer. Once the ED approves, Tourism Accounts pays it to this account.
            </p>
          )}
          {method === "transfer" ? (
            <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
              <Field id="refund-bank_name" label="Bank" required error={errors.bank_name}>
                <Input
                  id="refund-bank_name"
                  value={values.bank_name}
                  maxLength={100}
                  onChange={(event) => set("bank_name", event.target.value)}
                  aria-invalid={Boolean(errors.bank_name)}
                />
              </Field>
              <Field id="refund-account_number" label="Account number" required error={errors.account_number}>
                <Input
                  id="refund-account_number"
                  value={values.account_number}
                  inputMode="numeric"
                  maxLength={10}
                  onChange={(event) => set("account_number", event.target.value.replace(/\D/g, ""))}
                  aria-invalid={Boolean(errors.account_number)}
                  className="font-mono tracking-wide"
                />
              </Field>
              <Field id="refund-account_name" label="Account name" required error={errors.account_name}>
                <Input
                  id="refund-account_name"
                  value={values.account_name}
                  maxLength={200}
                  onChange={(event) => set("account_name", event.target.value)}
                  aria-invalid={Boolean(errors.account_name)}
                />
              </Field>
            </div>
          ) : null}
        </div>
      </Group>

      <Group title="Supporting document">
        <EvidenceDrop
          attached={attached}
          onChoose={(chosen) => {
            setFile(chosen);
            setErrors((current) => ({ ...current, evidence: "" }));
          }}
          onRemove={() => {
            setFile(null);
            setEvidence(null);
          }}
          error={errors.evidence}
          onError={(message) => setErrors((current) => ({ ...current, evidence: message }))}
        />
        {errors.evidence ? <p className="mt-2 text-xs text-destructive-text">{errors.evidence}</p> : null}
      </Group>

      {errors.form || errors.original_id || errors.non_field_errors ? (
        <p className="text-sm text-destructive-text">{errors.form || errors.original_id || errors.non_field_errors}</p>
      ) : null}

      <div className="flex flex-col-reverse gap-2 border-t border-border pt-5 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-xs text-muted-foreground">
          A first approver approves it, Internal Control checks it, then the ED approves it.
        </p>
        <Button onClick={submit} disabled={busy} className="bg-[#0d47a1] text-white hover:bg-[#0a3880]">
          {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
          {stage === "uploading"
            ? "Uploading document…"
            : stage === "saving"
              ? "Sending…"
              : stage === "checking"
                ? "Checking…"
                : editing
                  ? "Send again"
                  : "Send for approval"}
        </Button>
      </div>
    </section>
  );
}

type Loaded = { info: RefundInfo; initial: Values; kept: Evidence | null; reference?: string };

function NewRefund() {
  const router = useRouter();
  const params = useSearchParams();
  const editId = params.get("edit");
  const [fromId, setFromId] = useState(params.get("from"));
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoaded(null);
      setError("");
      try {
        if (editId) {
          const refund = await fetchRequest(editId);
          const details = refund.refund;
          if (!details) throw new Error("That request is not a refund.");
          const info = await fetchRefundInfo(details.original.id, editId);
          const typed = refund.foreign_selling_price ?? refund.selling_price;
          if (!cancelled)
            setLoaded({
              info,
              reference: refund.reference,
              kept: refund.evidence,
              initial: {
                payee_name: details.payee_name,
                payment_purpose: details.payment_purpose,
                amount: typed,
                vendor_refund: details.vendor_refund ?? "",
                cancellation_charge: details.cancellation_charge ?? "",
                service_charge: details.service_charge ?? "",
                reason: details.reason,
                client_approval: details.client_approval ? "yes" : "no",
                method: details.method,
                bank_name: details.bank_name,
                account_number: details.account_number,
                account_name: details.account_name,
              },
            });
        } else if (fromId) {
          const info = await fetchRefundInfo(fromId);
          if (!cancelled)
            setLoaded({
              info,
              kept: null,
              initial: { ...EMPTY, payee_name: info.original.client_name, payment_purpose: `Refund of ${info.original.reference}` },
            });
        }
      } catch (err) {
        if (!cancelled) setError(extractApiErrorMessage(err, "The transaction could not be loaded."));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [editId, fromId]);

  return (
    <div className="max-w-4xl space-y-6">
      <Link
        href={editId ? `/service-requests/requests/${editId}` : "/service-requests/requests"}
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" />
        {editId ? "Back to the refund" : "All requests"}
      </Link>

      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          {editId ? `Change ${loaded?.reference ?? "the refund"}` : "Request a refund"}
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {editId
            ? "Internal Control sent it back. Make the changes; it starts again at the first approval."
            : "A refund of one transaction, in part or in full. It never comes to more than the client paid."}
        </p>
      </div>

      {error ? (
        <PageErrorCard title="Cannot start this refund" message={error} onRetry={() => router.refresh()} />
      ) : !editId && !fromId ? (
        <FindTransaction onPick={(id) => setFromId(id)} />
      ) : loaded ? (
        <>
          <OriginalCard info={loaded.info} onChange={editId ? undefined : () => setFromId(null)} />
          {loaded.info.refusal ? null : (
            <RefundForm
              key={loaded.info.original.id}
              info={loaded.info}
              editing={editId}
              initial={loaded.initial}
              kept={loaded.kept}
              onSubmitted={(id, reference) => {
                toast.success(`${reference} sent for approval.`);
                router.push(`/service-requests/requests/${id}`);
              }}
            />
          )}
        </>
      ) : (
        <div className="space-y-4">
          <Skeleton className="h-40 rounded-xl" />
          <Skeleton className="h-80 rounded-xl" />
        </div>
      )}
    </div>
  );
}

export default function NewRefundPage() {
  // useSearchParams needs a Suspense boundary in the App Router.
  return (
    <Suspense fallback={<Skeleton className="h-80 rounded-xl" />}>
      <NewRefund />
    </Suspense>
  );
}
