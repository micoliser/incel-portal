import axios from "axios";

import { apiClient } from "@/lib/api-client";
import type { Evidence, ServiceRequestSummary } from "@/lib/api/service-requests";
import type { Paginated, UserSummary } from "@/lib/api/types";

export const CURRENCIES = ["NGN", "USD", "AED", "GBP", "EUR"] as const;
export type Currency = (typeof CURRENCIES)[number];
export type ClientStatus = "active" | "inactive";

export type CreditClient = {
  id: string;
  name: string;
  tin: string;
  contact_person: string;
  phone: string;
  email: string;
  address: string;
  /** Money is sent as text with 2 decimal places, e.g. "1500000.00". */
  credit_limit: string;
  credit_days: number;
  credit_utilization: string;
  /** Always credit limit minus credit utilization; may be negative. */
  available_balance: string;
  currency: Currency;
  status: ClientStatus;
  notes: string;
  /** Optional: who manages the client (from Sales) and who introduced it. */
  relationship_manager: UserSummary | null;
  referrer: UserSummary | null;
  created_by: UserSummary | null;
  updated_by: UserSummary | null;
  created_at: string;
  updated_at: string;
};

export type ClientFormValues = {
  name: string;
  tin: string;
  contact_person: string;
  phone: string;
  email: string;
  address: string;
  credit_limit: string;
  credit_days: string;
  credit_utilization: string;
  currency: Currency;
  status: ClientStatus;
  notes: string;
};

/** The two optional people on a client (and on a service request). */
export type PersonKind = "relationship_manager" | "referrer";
export type ClientPeople = Record<PersonKind, UserSummary | null>;

export const PERSON_LABELS: Record<PersonKind, string> = {
  relationship_manager: "Relationship manager",
  referrer: "Referrer",
};

/** What the form sends: its text fields, and the people by user id (null clears). */
export type ClientPayload = Partial<ClientFormValues> & Partial<Record<`${PersonKind}_id`, number | null>>;

/** Every field a client's history or an import row can show. */
export type ClientField = keyof ClientFormValues | PersonKind;

export type ClientChange = {
  id: string;
  /** "repayment" and "reversal": a repayment recorded or reversed by Tourism Accounts (2026-12-18). */
  source: "created" | "edited" | "imported" | "request" | "repayment" | "reversal";
  changed_by: UserSummary | null;
  /** {field: [old, new]} */
  changes: Record<string, [string, string]>;
  file_name: string | null;
  /** What caused it, for request-driven changes, e.g. "TKT-2026-00042 submitted". */
  note: string;
  created_at: string;
};

export type ClientImportRecord = {
  id: string;
  file_name: string;
  uploaded_by: UserSummary | null;
  rows: number;
  created_count: number;
  updated_count: number;
  rejected_count: number;
  created_at: string;
};

export type ImportRowValues = Partial<Record<ClientField, string | number>>;

export type ImportNotice = {
  code:
    | "unrecognised_columns"
    | "default_status"
    | "default_currency"
    | "default_credit_utilization"
    | "available_balance_ignored"
    | "over_limit"
    | "utilization_replaced";
  message: string;
  columns?: string[];
  /** over_limit rows carry available_balance; utilization_replaced rows carry current, new and open_requests. */
  rows?: {
    row: number;
    name: string;
    currency: string;
    available_balance?: string;
    current?: string;
    new?: string;
    open_requests?: number;
  }[];
};

export type DuplicateGroup = {
  id: string;
  reason: string;
  rows: { row: number; values: ImportRowValues }[];
  existing: { id: string; values: ImportRowValues } | null;
};

export type ImportPreview = {
  file_name: string;
  column_errors: string[];
  row_errors: { row: number; field: string; column: string; message: string }[];
  can_import: boolean;
  notices: ImportNotice[];
  duplicates: DuplicateGroup[];
  rows: { row: number; values: ImportRowValues; duplicate_group: string | null }[];
  summary: { rows: number; new: number; duplicate_groups: number };
  /** What the preview showed; confirm sends it back and is refused if the clients changed since. */
  fingerprint?: string;
};

/** For a duplicate group: "reject", or the row number to import (or update the existing client with). */
export type ImportDecisions = Record<string, "reject" | number>;

export const FIELD_LABELS: Record<ClientField, string> = {
  name: "Name",
  tin: "TIN",
  contact_person: "Contact person",
  phone: "Phone",
  email: "Email",
  address: "Address",
  credit_limit: "Credit limit",
  credit_days: "Credit days",
  credit_utilization: "Credit utilization",
  currency: "Currency",
  status: "Status",
  notes: "Notes",
  ...PERSON_LABELS,
};

export async function fetchClients(params: Record<string, string | number>) {
  const response = await apiClient.get<Paginated<CreditClient>>("/clients", { params });
  return response.data;
}

export async function fetchClient(id: string) {
  const response = await apiClient.get<CreditClient>(`/clients/${id}`);
  return response.data;
}

export async function createClient(values: ClientPayload) {
  const response = await apiClient.post<CreditClient>("/clients", values);
  return response.data;
}

/** `updatedAt` is the client's updated_at when the form was opened: the API refuses
 *  a change to its figures if the client has changed since. */
export async function updateClient(id: string, values: ClientPayload, updatedAt: string) {
  const response = await apiClient.patch<CreditClient>(`/clients/${id}`, { ...values, updated_at: updatedAt });
  return response.data;
}

/** Staff who can be picked as a relationship manager or a referrer. */
export const PEOPLE_ENDPOINT = "/clients/people";

export async function fetchClientHistory(id: string, page = 1) {
  const response = await apiClient.get<Paginated<ClientChange>>(`/clients/${id}/history`, { params: { page } });
  return response.data;
}

/** Credit clients (with limits) or cash clients (2026-12-09): each has its own list, history and import. */
export type ClientKind = "credit" | "cash";

const KIND_BASE: Record<ClientKind, string> = { credit: "/clients", cash: "/cash-clients" };

export async function fetchClientImports(page = 1, kind: ClientKind = "credit") {
  const response = await apiClient.get<Paginated<ClientImportRecord>>(`${KIND_BASE[kind]}/imports`, { params: { page } });
  return response.data;
}

export async function downloadImportTemplate(kind: ClientKind = "credit") {
  const response = await apiClient.get<Blob>(`${KIND_BASE[kind]}/imports/template`, { responseType: "blob" });
  return response.data;
}

function fileForm(file: File, extra: Record<string, string> = {}) {
  const form = new FormData();
  form.append("file", file);
  for (const [key, value] of Object.entries(extra)) form.append(key, value);
  return form;
}

// The client's default JSON content type would make axios turn the FormData
// into JSON. With multipart, axios leaves the body alone and the browser sets
// the boundary.
const multipart = { headers: { "Content-Type": "multipart/form-data" } };

export async function previewImport(file: File, kind: ClientKind = "credit") {
  const response = await apiClient.post<ImportPreview>(`${KIND_BASE[kind]}/imports/preview`, fileForm(file), multipart);
  return response.data;
}

export async function confirmImport(file: File, decisions: ImportDecisions, fingerprint: string, kind: ClientKind = "credit") {
  const response = await apiClient.post<ClientImportRecord>(
    `${KIND_BASE[kind]}/imports/confirm`,
    fileForm(file, { confirmed: "true", decisions: JSON.stringify(decisions), fingerprint }),
    multipart,
  );
  return response.data;
}

/** Field messages from a 400 ({error: {details: {field: [message]}}}), first message per field. */
export function fieldErrors(error: unknown): Record<string, string> {
  if (!axios.isAxiosError(error)) return {};
  const details = (error.response?.data as { error?: { details?: Record<string, unknown> } } | undefined)?.error
    ?.details;
  if (!details || typeof details !== "object") return {};
  const result: Record<string, string> = {};
  for (const [field, value] of Object.entries(details)) {
    const message = Array.isArray(value) ? value.find((item) => typeof item === "string") : value;
    if (typeof message === "string") result[field] = message;
  }
  return result;
}

export function formatMoney(amount: string | number | undefined | null, currency: string = "NGN") {
  const value = typeof amount === "number" ? amount : Number(amount ?? 0);
  if (!Number.isFinite(value)) return String(amount ?? "");
  try {
    return new Intl.NumberFormat("en-NG", { style: "currency", currency, minimumFractionDigits: 2 }).format(value);
  } catch {
    return `${currency} ${value.toFixed(2)}`;
  }
}

export function isNegative(amount: string | number | undefined | null) {
  return Number(amount ?? 0) < 0;
}

// Cash clients (2026-12-09) ----------------------------------------------------

/** A client who pays cash: a credit client's details without the credit figures. Only the name is required. */
export type CashClient = {
  id: string;
  name: string;
  tin: string;
  contact_person: string;
  phone: string;
  email: string;
  address: string;
  status: ClientStatus;
  notes: string;
  relationship_manager: UserSummary | null;
  referrer: UserSummary | null;
  created_by: UserSummary | null;
  updated_by: UserSummary | null;
  created_at: string;
  updated_at: string;
};

export type CashClientFormValues = Pick<
  ClientFormValues,
  "name" | "tin" | "contact_person" | "phone" | "email" | "address" | "status" | "notes"
>;

export type CashClientPayload = Partial<CashClientFormValues> & Partial<Record<`${PersonKind}_id`, number | null>>;

export async function fetchCashClients(params: Record<string, string | number>) {
  const response = await apiClient.get<Paginated<CashClient>>("/cash-clients", { params });
  return response.data;
}

export async function fetchCashClient(id: string) {
  const response = await apiClient.get<CashClient>(`/cash-clients/${id}`);
  return response.data;
}

export async function createCashClient(values: CashClientPayload) {
  const response = await apiClient.post<CashClient>("/cash-clients", values);
  return response.data;
}

export async function updateCashClient(id: string, values: CashClientPayload) {
  const response = await apiClient.patch<CashClient>(`/cash-clients/${id}`, values);
  return response.data;
}

export async function fetchCashClientHistory(id: string, page = 1) {
  const response = await apiClient.get<Paginated<ClientChange>>(`/cash-clients/${id}/history`, { params: { page } });
  return response.data;
}

/** The cash client fields an import or a history can show, in the template's order. */
export const CASH_CLIENT_FIELDS: ClientField[] = [
  "name",
  "tin",
  "contact_person",
  "phone",
  "email",
  "address",
  "status",
  "notes",
  "relationship_manager",
  "referrer",
];


// A client's figures, transactions and repayments (2026-12-18) ----------------

/** All time: transactions that went through, what they sold for and earned (Naira). */
export type ClientSummary = {
  transactions: number;
  sold: string;
  revenue: string;
  pending_approval: number;
  cancelled_or_voided: number;
  last_transaction_at: string | null;
  /** Credit clients: amounts in the client's currency. */
  currency?: string;
  charged?: string;
  repayments?: number;
  repaid?: string;
  credit_notes?: string;
  /** Cash clients: in Naira. */
  received?: string;
  owed?: string;
  unpaid_transactions?: number;
};

export async function fetchClientSummary(id: string, kind: ClientKind = "credit") {
  const response = await apiClient.get<ClientSummary>(`${KIND_BASE[kind]}/${id}/summary`);
  return response.data;
}

/** The client's requests the viewer can see, newest first. */
export async function fetchClientTransactions(id: string, page = 1, kind: ClientKind = "credit") {
  const response = await apiClient.get<Paginated<ServiceRequestSummary>>(`${KIND_BASE[kind]}/${id}/transactions`, {
    params: { page },
  });
  return response.data;
}

export type Repayment = {
  id: string;
  amount: string;
  currency: string;
  paid_on: string;
  note: string;
  proof_name: string;
  proof_type: string;
  recorded_by: UserSummary | null;
  created_at: string;
  utilization_before: string;
  utilization_after: string;
  reversed_at: string | null;
  reversed_by: UserSummary | null;
  reversal_reason: string;
};

export type RepaymentPayload = {
  amount: string;
  paid_on: string;
  note: string;
  proof?: Evidence | null;
};

export async function fetchRepayments(id: string, page = 1) {
  const response = await apiClient.get<Paginated<Repayment>>(`/clients/${id}/repayments`, { params: { page } });
  return response.data;
}

/** Checks the figures before the proof is uploaded (Tourism Accounts). */
export async function checkRepayment(id: string, payload: RepaymentPayload) {
  await apiClient.post(`/clients/${id}/repayments`, { ...payload, proof: null, check_only: true });
}

export async function recordRepayment(id: string, payload: RepaymentPayload) {
  const response = await apiClient.post<Repayment>(`/clients/${id}/repayments`, payload);
  return response.data;
}

export async function reverseRepayment(id: string, repaymentId: string, reason: string) {
  const response = await apiClient.post<Repayment>(`/clients/${id}/repayments/${repaymentId}/reverse`, { reason });
  return response.data;
}

export async function repaymentProofUrl(id: string, repaymentId: string) {
  const response = await apiClient.get<{ url: string }>(`/clients/${id}/repayments/${repaymentId}/proof`);
  return response.data.url;
}
