import {
  proofFields,
  proofFromEvidence,
  proofsOf,
  type Evidence,
  type ProofFile,
  type RefundInfo,
  type RefundMethod,
  type RefundPayload,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";

import { moneyMinus, toNaira } from "./model";

/* The refund wizard's steps, values and checks. The server checks everything
   again (refunds.py); these only catch what can be seen before sending. */

export const REFUND_STEPS = [
  { id: "service", label: "Service", short: "Service" },
  { id: "transaction", label: "Transaction", short: "Transaction" },
  { id: "details", label: "Refund details", short: "Details" },
  { id: "approval", label: "Client approval", short: "Approval" },
  { id: "amount", label: "Amount", short: "Amount" },
  { id: "method", label: "Refund method", short: "Method" },
  { id: "document", label: "Payment evidence", short: "Evidence" },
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
  /** The client approval document, up to five files (uploaded only on submit). */
  approval_files: ProofFile[];
  /** The charges come first; the amount to refund is worked out from them (refundAmount). */
  vendor_refund: string;
  service_charge: string;
  /** Credit clients choose; a cash client is always refunded by transfer. */
  method: "" | RefundMethod;
  bank_name: string;
  account_number: string;
  account_name: string;
  /** The payment evidence (proof the client paid), up to five: already uploaded (kept when changing a refund) or chosen now (uploaded only on submit). Required for cash clients only. */
  proofs: ProofFile[];
};

export const EMPTY_REFUND: RefundValues = {
  info: null,
  payee_name: "",
  payment_purpose: "",
  reason: "",
  client_approval: "",
  approval_files: [],
  vendor_refund: "",
  service_charge: "",
  method: "",
  bank_name: "",
  account_number: "",
  account_name: "",
  proofs: [],
};

/** Which step each field the server may refuse is on. */
export const REFUND_FIELD_STEP: Record<string, RefundStepId> = {
  original_id: "transaction",
  payee_name: "details",
  payment_purpose: "details",
  reason: "details",
  client_approval: "approval",
  client_approval_files: "approval",
  amount: "amount",
  vendor_refund: "amount",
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

/** The amount to refund: the airline / vendor refund less the service charge (null until both are typed). */
export function refundAmount(values: RefundValues): number | null {
  const vendor = amountOf(values.vendor_refund);
  const charge = amountOf(values.service_charge);
  if (vendor === null || charge === null) return null;
  return moneyMinus(vendor, charge);
}

/** The amount in Naira, for a refund in another currency (at the original's rate). */
export function nairaOf(values: RefundValues): number | null {
  const info = values.info;
  const amount = refundAmount(values);
  if (!info?.currency || !info.original.pricing_rate || amount === null) return null;
  return toNaira(amount, { currency: info.currency, rate: Number(info.original.pricing_rate), locked: true });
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
  }
  if (step === "approval") {
    if (!values.client_approval) problems.client_approval = "Say whether the client approved this refund.";
    else if (values.client_approval === "no") problems.client_approval = NO_APPROVAL;
    else if (!values.approval_files.length) problems.client_approval_files = "Attach the client approval document (an image or a PDF).";
  }
  if (step === "amount") {
    const names = { vendor_refund: "the airline / vendor refund", service_charge: "the service charge" } as const;
    for (const field of ["vendor_refund", "service_charge"] as const) {
      const value = amountOf(values[field]);
      if (!plain(values[field])) problems[field] = `Enter ${names[field]} (0 if there is none).`;
      else if (value === null || value < 0) problems[field] = "Enter an amount of 0 or more.";
    }
    const amount = refundAmount(values);
    if (!problems.vendor_refund && !problems.service_charge && amount !== null && amount <= 0) {
      problems.service_charge = "The service charge must be less than the airline / vendor refund: there must be something to refund.";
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
  if (step === "document" && !isCredit(values) && !values.proofs.length) {
    problems.evidence = "Attach the payment evidence: proof the client paid (an image or a PDF).";
  }
  return problems;
}

/** Shown when the client has not approved: the refund stops there. */
export const NO_APPROVAL = "A refund needs the client's approval. Get it, then make the refund.";

export function refundPayload(values: RefundValues, files: Evidence[], approval: Evidence[], clientToken?: string): RefundPayload {
  const method = methodOf(values);
  const transfer = method === "transfer";
  const amount = refundAmount(values);
  return {
    original_id: values.info?.original.id ?? "",
    payee_name: values.payee_name.trim(),
    payment_purpose: values.payment_purpose.trim(),
    amount: amount === null ? null : amount.toFixed(2),
    vendor_refund: optional(values.vendor_refund),
    service_charge: optional(values.service_charge),
    reason: values.reason.trim(),
    client_approval: values.client_approval === "" ? null : values.client_approval === "yes",
    client_approval_files: approval,
    method,
    bank_name: transfer ? values.bank_name.trim() : "",
    account_number: transfer ? values.account_number.trim() : "",
    account_name: transfer ? values.account_name.trim() : "",
    ...proofFields(files),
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
    approval_files: (details.client_approval_files ?? []).map(proofFromEvidence),
    vendor_refund: details.vendor_refund ?? "",
    service_charge: details.service_charge ?? "",
    method: details.method,
    bank_name: details.bank_name,
    account_number: details.account_number,
    account_name: details.account_name,
    proofs: proofsOf(refund.evidence, refund.evidence_files),
  };
}
