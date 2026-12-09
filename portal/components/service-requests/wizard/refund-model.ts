import type { Evidence, RefundInfo, RefundMethod, RefundPayload, ServiceRequestDetail } from "@/lib/api/service-requests";

/* The refund wizard's steps, values and checks. The server checks everything
   again (refunds.py); these only catch what can be seen before sending. */

export const REFUND_STEPS = [
  { id: "service", label: "Service", short: "Service" },
  { id: "transaction", label: "Transaction", short: "Transaction" },
  { id: "details", label: "Refund details", short: "Details" },
  { id: "amount", label: "Amount", short: "Amount" },
  { id: "method", label: "Refund method", short: "Method" },
  { id: "document", label: "Supporting document", short: "Document" },
  { id: "review", label: "Review & submit", short: "Review" },
] as const;
export type RefundStepId = (typeof REFUND_STEPS)[number]["id"];
export type Errors = Record<string, string>;

export const refundStepIndex = (step: RefundStepId) => REFUND_STEPS.findIndex((s) => s.id === step);

export type RefundValues = {
  /** The transaction refunded, with what it was paid and what is left. */
  info: RefundInfo | null;
  payee_name: string;
  payment_purpose: string;
  reason: string;
  client_approval: "" | "yes" | "no";
  amount: string;
  vendor_refund: string;
  cancellation_charge: string;
  service_charge: string;
  /** Credit clients choose; a cash client is always refunded by transfer. */
  method: "" | RefundMethod;
  bank_name: string;
  account_number: string;
  account_name: string;
  /** The document already uploaded (kept when changing a refund). */
  evidence: Evidence | null;
  /** A document chosen but not uploaded yet: it goes up only on submit. */
  evidence_file: File | null;
};

export const EMPTY_REFUND: RefundValues = {
  info: null,
  payee_name: "",
  payment_purpose: "",
  reason: "",
  client_approval: "",
  amount: "",
  vendor_refund: "",
  cancellation_charge: "",
  service_charge: "",
  method: "",
  bank_name: "",
  account_number: "",
  account_name: "",
  evidence: null,
  evidence_file: null,
};

/** Which step each field the server may refuse is on. */
export const REFUND_FIELD_STEP: Record<string, RefundStepId> = {
  original_id: "transaction",
  payee_name: "details",
  payment_purpose: "details",
  reason: "details",
  client_approval: "details",
  amount: "amount",
  vendor_refund: "amount",
  cancellation_charge: "amount",
  service_charge: "amount",
  method: "method",
  bank_name: "method",
  account_number: "method",
  account_name: "method",
  evidence: "document",
};

const plain = (value: string) => value.replace(/,/g, "").trim();
const optional = (value: string) => (plain(value) ? plain(value) : null);

export const isCredit = (values: RefundValues) => values.info?.original.payment_type === "credit";

/** How it is refunded: what a credit client chose, always a transfer for cash. */
export const methodOf = (values: RefundValues): "" | RefundMethod => (isCredit(values) ? values.method : "transfer");

/** The amount typed, as a number, or null when blank or not a number. */
export function amountOf(value: string): number | null {
  if (!plain(value)) return null;
  const number = Number(plain(value));
  return Number.isFinite(number) ? number : null;
}

/** The amount in Naira, for a refund in another currency (at the original's rate). */
export function nairaOf(values: RefundValues): number | null {
  const info = values.info;
  const amount = amountOf(values.amount);
  if (!info?.currency || !info.original.pricing_rate || amount === null) return null;
  return Math.round(amount * Number(info.original.pricing_rate) * 100) / 100;
}

/** Fills the payee and purpose from the transaction the first time one is picked. */
export function withOriginal(values: RefundValues, info: RefundInfo): RefundValues {
  return {
    ...values,
    info,
    payee_name: values.payee_name || info.original.client_name,
    payment_purpose: values.payment_purpose || `Refund of ${info.original.reference}`,
    method: info.original.payment_type === "credit" ? values.method : "",
  };
}

export function checkRefundStep(step: RefundStepId, values: RefundValues): Errors {
  const problems: Errors = {};
  if (step === "transaction") {
    if (!values.info) problems.original_id = "Pick the transaction to refund.";
    else if (values.info.refusal) problems.original_id = values.info.refusal;
  }
  if (step === "details") {
    if (!values.payee_name.trim()) problems.payee_name = "Enter the payee.";
    if (!values.payment_purpose.trim()) problems.payment_purpose = "Enter the payment purpose.";
    if (!values.reason.trim()) problems.reason = "Say why the client is refunded.";
    if (!values.client_approval) problems.client_approval = "Say whether the client approved this refund.";
  }
  if (step === "amount") {
    const amount = amountOf(values.amount);
    if (!plain(values.amount)) problems.amount = "Enter the amount to refund.";
    else if (amount === null || amount <= 0) problems.amount = "The amount must be more than 0.";
    for (const field of ["vendor_refund", "cancellation_charge", "service_charge"] as const) {
      const value = amountOf(values[field]);
      if (plain(values[field]) && (value === null || value < 0)) problems[field] = "Enter an amount of 0 or more.";
    }
  }
  if (step === "method") {
    if (isCredit(values) && !values.method) problems.method = "Choose a credit note or a transfer.";
    if (methodOf(values) === "transfer") {
      if (!values.bank_name.trim()) problems.bank_name = "Enter the bank.";
      if (!/^\d{10}$/.test(values.account_number.trim())) problems.account_number = "Enter the 10-digit account number.";
      if (!values.account_name.trim()) problems.account_name = "Enter the account name.";
    }
  }
  if (step === "document" && !values.evidence_file && !values.evidence) {
    problems.evidence = "Attach the supporting document (an image or a PDF).";
  }
  return problems;
}

export function refundPayload(values: RefundValues, evidence: Evidence, clientToken?: string): RefundPayload {
  const method = methodOf(values);
  const transfer = method === "transfer";
  return {
    original_id: values.info?.original.id ?? "",
    payee_name: values.payee_name.trim(),
    payment_purpose: values.payment_purpose.trim(),
    amount: plain(values.amount),
    vendor_refund: optional(values.vendor_refund),
    cancellation_charge: optional(values.cancellation_charge),
    service_charge: optional(values.service_charge),
    reason: values.reason.trim(),
    client_approval: values.client_approval === "" ? null : values.client_approval === "yes",
    method,
    bank_name: transfer ? values.bank_name.trim() : "",
    account_number: transfer ? values.account_number.trim() : "",
    account_name: transfer ? values.account_name.trim() : "",
    evidence,
    client_token: clientToken,
  };
}

/** A refund sent back for changes, as the wizard's values. */
export function refundValuesFrom(refund: ServiceRequestDetail, info: RefundInfo): RefundValues {
  const details = refund.refund!;
  return {
    info,
    payee_name: details.payee_name,
    payment_purpose: details.payment_purpose,
    reason: details.reason,
    client_approval: details.client_approval ? "yes" : "no",
    amount: refund.foreign_selling_price ?? refund.selling_price,
    vendor_refund: details.vendor_refund ?? "",
    cancellation_charge: details.cancellation_charge ?? "",
    service_charge: details.service_charge ?? "",
    method: details.method,
    bank_name: details.bank_name,
    account_number: details.account_number,
    account_name: details.account_name,
    evidence: refund.evidence,
    evidence_file: null,
  };
}
