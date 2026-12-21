import { apiClient } from "@/lib/api-client";
import type { Paginated, UserSummary } from "@/lib/api/types";
import type { Flight } from "@/lib/flights";

export type ServiceKind = "ticket" | "visa" | "hotel" | "other_service" | "travel_package" | "refund";
/** The services made with the request wizard (a refund has its own form). */
export type WizardService = Exclude<ServiceKind, "refund">;
/** What a travel package can contain: the other four services. */
export type ComponentKind = Exclude<ServiceKind, "travel_package" | "refund">;

export const SERVICES: Record<ServiceKind, { label: string; noun: string; endpoint: string }> = {
  ticket: { label: "Ticket", noun: "ticket", endpoint: "tickets" },
  visa: { label: "Visa", noun: "visa", endpoint: "visas" },
  hotel: { label: "Hotel booking", noun: "hotel booking", endpoint: "hotels" },
  other_service: { label: "Other service", noun: "service", endpoint: "other-services" },
  travel_package: { label: "Travel package", noun: "travel package", endpoint: "travel-packages" },
  refund: { label: "Refund", noun: "refund", endpoint: "refunds" },
};

/** Submitted is done: there is no "completed" step (removed 2026-12-07). */
/** Voided: undone by its submitter on the day it was submitted, with no charge (not a cancel). */
/** Sent back: a refund Internal Control returned to its submitter for changes. */
export type RequestStatus = "submitted" | "pending_approval" | "approved" | "rejected" | "cancelled" | "voided" | "sent_back";
/** The daily review mark, separate from the status ("" = not a transaction yet, or no longer). */
export type ReviewStatus = "" | "awaiting" | "reviewed" | "changes_requested";

export const REVIEW_LABELS: Record<Exclude<ReviewStatus, "">, string> = {
  awaiting: "Awaiting review",
  reviewed: "Reviewed",
  changes_requested: "Changes requested",
};
export type PaymentType = "cash" | "credit";
export type PartyType = "client" | "affiliate";

export const STATUS_LABELS: Record<RequestStatus, string> = {
  submitted: "Submitted",
  pending_approval: "Pending approval",
  approved: "Approved",
  rejected: "Rejected",
  cancelled: "Cancelled",
  voided: "Voided",
  sent_back: "Sent back",
};

export const FOREIGN_CURRENCIES = ["USD", "AED", "GBP", "EUR"] as const;

/** Payment evidence: images and PDFs, at most 5 MB. */
export const EVIDENCE_TYPES = [
  "image/jpeg",
  "image/png",
  "image/webp",
  "image/gif",
  "image/heic",
  "image/heif",
  "application/pdf",
];
export const EVIDENCE_ACCEPT = ".jpg,.jpeg,.png,.webp,.gif,.heic,.heif,.pdf," + EVIDENCE_TYPES.join(",");
export const EVIDENCE_MAX_BYTES = 5 * 1024 * 1024;

export type Evidence = { object_key: string; file_name: string; content_type: string; size: number };

export type ServiceRequestSummary = {
  id: string;
  service: ServiceKind;
  reference: string;
  title: string;
  status: RequestStatus;
  /** The head of Operations reviews first ("review", 2026-12-18); refunds pass Internal Control ("recommend") between the two approvals. */
  approval_stage: "" | "review" | "first" | "recommend" | "final";
  payment_type: PaymentType;
  party_type: PartyType;
  client_name: string;
  selling_price: string;
  /** The people it is for: passengers, applicants or guests (empty for other services). */
  passengers: string[];
  pnr: string;
  submitted_by: UserSummary;
  created_at: string;
  updated_at: string;
  review_status: ReviewStatus;
  /** YYYY-MM-DD: the Lagos day it went through, whose review it belongs to. */
  review_day: string | null;
  /** Cash received above the selling price: in the pricing currency when paid in it, otherwise in Naira ("NGN"). */
  excess_received: { amount: string; currency: string } | null;
  /** Edit after review: asked for by the submitter, or granted by the head of Operations ("" = neither). */
  edit_status: EditStatus;
  /** Changed by an edit after its review at least once. */
  edited_after_review: boolean;
  /** Cash only ("" for credit). */
  payment_status: PaymentStatus;
  /** Cash: still owed (negative: the excess received), in the pricing currency when every payment was in it, else "NGN". */
  balance_due: { amount: string; currency: string } | null;
  /** Its refunds the ED approved, against what the client paid ("" = none). */
  refund_status: RefundStatus;
  /** A refund: the transaction it refunds. */
  refund_of: { id: string; reference: string } | null;
  /** YYYY-MM-DD: cash still owed, the day the client said it would pay the rest. */
  pay_by: string | null;
};

export type RefundStatus = "" | "partly_refunded" | "refunded";

export const REFUND_STATUS_LABELS: Record<Exclude<RefundStatus, "">, string> = {
  partly_refunded: "Partly refunded",
  refunded: "Refunded",
};

export type RefundMethod = "credit_note" | "transfer";

export const REFUND_METHOD_LABELS: Record<RefundMethod, string> = {
  credit_note: "Credit note",
  transfer: "Transfer",
};

/** A refund's own fields. Its amount is the request's selling price (and foreign_selling_price, as typed). */
export type RefundDetails = {
  original: {
    id: string;
    reference: string;
    title: string;
    service: ServiceKind;
    payment_type: PaymentType;
    first_paid_on: string;
    pnr: string;
    selling_price: string;
    foreign_selling_price: string | null;
    pricing_currency: string;
    /** What the client paid, in the currency it is compared in ("NGN" or the pricing currency). */
    paid: { amount: string; currency: string };
  };
  payee_name: string;
  payment_purpose: string;
  /** Typed in the refund's currency. Required since 2026-12-21 (null on some older refunds). */
  vendor_refund: string | null;
  /** No longer asked (2026-12-21): set on older refunds only. */
  cancellation_charge: string | null;
  service_charge: string | null;
  reason: string;
  client_approval: boolean;
  /** The client approval document's files, in order (2026-12-21; empty on older refunds). */
  client_approval_files: Evidence[];
  method: RefundMethod;
  bank_name: string;
  account_number: string;
  account_name: string;
  /** A credit note taken off what the client owes. */
  credit_restored: boolean;
  /** A transfer: waiting for Tourism Accounts, or paid out with proof. */
  payout_status: "" | "awaiting" | "paid_out";
  paid_out_at: string | null;
  paid_out_by: UserSummary | null;
  payout_name: string;
  /** Every payout proof file, in order (the first is payout_name). */
  payout_files: ProofName[];
};

/** One refund of a transaction, on the transaction's page. */
export type RefundSummary = {
  id: string;
  reference: string;
  status: RequestStatus;
  approval_stage: ServiceRequestSummary["approval_stage"];
  selling_price: string;
  foreign_selling_price: string | null;
  pricing_currency: string;
  created_at: string;
};

/** What a refund of a transaction starts from. Amounts compared in `compared_in` ("NGN" or the pricing currency). */
export type RefundInfo = {
  original: {
    id: string;
    reference: string;
    title: string;
    service: ServiceKind;
    service_label: string;
    payment_type: PaymentType;
    client_name: string;
    first_paid_on: string;
    selling_price: string;
    foreign_selling_price: string | null;
    pricing_currency: string;
    pricing_rate: string | null;
    pnr: string;
  };
  /** The refund's currency: the original's pricing currency ("" for Naira). */
  currency: string;
  compared_in: string;
  paid: string;
  refunded: string;
  refundable: string;
  /** Why it cannot be refunded ("" when it can). */
  refusal: string;
  /** A credit client: what it owes now. */
  client_owes: { amount: string; currency: string } | null;
};

export type RefundPayload = {
  original_id: string;
  payee_name: string;
  payment_purpose: string;
  /** In the refund's currency: the airline / vendor refund less the service charge (checked by the server). */
  amount: string | null;
  vendor_refund: string | null;
  service_charge: string | null;
  reason: string;
  client_approval: boolean | null;
  /** The client approval document (up to 5 files), required. */
  client_approval_files: Evidence[];
  /** Credit clients choose; cash is always a transfer. */
  method: RefundMethod | "";
  bank_name: string;
  account_number: string;
  account_name: string;
  /** The first payment evidence file (proof the client paid; required for cash only); `evidence_files` has every one (up to 5). */
  evidence: Evidence | null;
  evidence_files?: Evidence[];
  check_only?: boolean;
  client_token?: string;
};

/** A proof file's name and type (to open it by its number, from 1). */
export type ProofName = { file_name: string; content_type: string };

export type PaymentStatus = "" | "not_paid" | "partially_paid" | "paid";

export const PAYMENT_STATUS_LABELS: Record<Exclude<PaymentStatus, "">, string> = {
  not_paid: "Not paid",
  partially_paid: "Partially paid",
  paid: "Paid",
};

/** Tourism Accounts' answer on a payment. Confirmed with no name or date: reviewed before confirming began. */
export type PaymentCheck = {
  status: "waiting" | "confirmed" | "not_received";
  at: string | null;
  by: UserSummary | null;
  /** Why it was not received. */
  reason: string;
};

/** A payment added after submission, with its proof. */
export type RequestPayment = {
  id: string;
  /** In Naira. */
  amount: string;
  /** "" for Naira; otherwise the currency, its rate and the amount as typed. */
  currency: string;
  rate: string | null;
  foreign_amount: string | null;
  evidence_name: string;
  evidence_type: string;
  /** Every proof file, in order (the first is evidence_name). */
  evidence_files: ProofName[];
  recorded_by: UserSummary;
  created_at: string;
  confirmation: PaymentCheck;
};

export type EditStatus = "" | "requested" | "granted";

export const EDIT_LABELS: Record<Exclude<EditStatus, "">, string> = {
  requested: "Edit requested",
  granted: "Edit granted",
};

export type TicketDetails = {
  passengers: string[];
  airline: string;
  pnr: string;
  departure_date: string;
  return_date: string | null;
  route: string;
  /** Several flights, each with its route and date; the route and dates above come from them. Null otherwise. */
  flights: Flight[] | null;
  vendor: string;
  /** The discount in Naira (worked out when it was typed in another currency). */
  published_fare: string | null;
  net_commission: string | null;
  commission_given: string | null;
  balance_commission: string | null;
  /** "" when the discount was in Naira; otherwise its currency, rate and the amounts as typed. */
  discount_currency: string;
  discount_rate: string | null;
  foreign_published_fare: string | null;
  foreign_net_commission: string | null;
  foreign_commission_given: string | null;
  foreign_balance_commission: string | null;
};

export type VisaDetails = { applicants: string[]; country: string; visa_type: string; vendor: string };
export type HotelDetails = {
  guests: string[];
  check_in: string;
  check_out: string;
  hotel_name: string;
  location: string;
  room_type: string;
  vendor: string;
};
export type OtherServiceDetails = {
  /** The people using the service (null on requests made before 2026-12-09). */
  beneficiaries: string[] | null;
  service_type: string;
  provider: string;
  service_date: string;
  duration: string;
  vendor: string;
};

export type PackageDetails = {
  travellers: string[];
  travel_start: string;
  travel_end: string | null;
  package_name: string;
  primary_vendor: string;
};

export type PackageComponent = {
  id: string;
  position: number;
  kind: ComponentKind;
  /** That service's own fields, as on a standalone request of it. */
  details: Record<string, string | string[] | Flight[] | null>;
  /** In Naira. */
  selling_price: string;
  cost_price: string;
  /** As typed, when the package is priced in another currency. */
  foreign_selling_price: string | null;
  foreign_cost_price: string | null;
  /** Each person's prices; the prices above are their totals. Null: priced as a whole. */
  participant_prices: PersonPrices[] | null;
};

/** One person's own prices (2026-12-09). Amounts are text; Naira unless named foreign_ (as typed). */
export type PersonPrices = {
  name: string;
  selling_price: string | null;
  cost_price: string | null;
  revenue: string | null;
  foreign_selling_price: string | null;
  foreign_cost_price: string | null;
  foreign_revenue: string | null;
  /** A ticket's discount, when it has one. */
  published_fare?: string | null;
  net_commission?: string | null;
  commission_given?: string | null;
  balance_commission?: string | null;
  foreign_published_fare?: string | null;
  foreign_net_commission?: string | null;
  foreign_commission_given?: string | null;
  foreign_balance_commission?: string | null;
};

/** What a form sends for one person, in the order of the names. */
export type PersonPricesPayload = {
  selling_price: string | null;
  cost_price?: string | null;
  published_fare?: string | null;
  net_commission?: string | null;
  commission_given?: string | null;
};

export type ServiceRequestDetail = ServiceRequestSummary & {
  ticket: TicketDetails | null;
  visa: VisaDetails | null;
  hotel: HotelDetails | null;
  other_service: OtherServiceDetails | null;
  package: PackageDetails | null;
  components: PackageComponent[];
  client_id: string | null;
  /**
   * A change to this transaction waiting for the two approvals, or null. Until it is
   * approved the transaction stands as it was; rejected, the change is dropped.
   */
  held_change?: {
    changes: [string, string, string][];
    reason: string;
    after_review: boolean;
    created_at: string;
    created_by: UserSummary | null;
  } | null;
  /** A cash request's client picked from the cash client list, or null for a typed name. */
  cash_client?: { id: string; name: string; status: "active" | "inactive" } | null;
  cost_price: string;
  revenue: string;
  /** "" for Naira; otherwise the currency the prices were typed in, its rate and the prices as typed. */
  pricing_currency: string;
  pricing_rate: string | null;
  foreign_selling_price: string | null;
  foreign_cost_price: string | null;
  foreign_revenue: string | null;
  /** Each person's prices; the prices above are their totals. Null: priced as a whole (before 2026-12-09). */
  participant_prices: PersonPrices[] | null;
  /** Cash: in Naira. */
  amount_paid: string | null;
  /** "" for Naira; otherwise the currency the client paid in, its rate and the amount as typed. */
  payment_currency: string;
  payment_rate: string | null;
  foreign_amount_paid: string | null;
  evidence: Evidence | null;
  /** Every payment evidence file, in order; the first is `evidence`. */
  evidence_files: Evidence[];
  credit: {
    currency: string;
    credit_limit: string;
    utilization: string;
    available_balance: string;
    requested_amount: string;
    balance_after_request: string;
  } | null;
  decisions: {
    id: string;
    /** "recommend": Internal Control's check of a refund ("approved" there means recommended). */
    stage: "review" | "first" | "recommend" | "final";
    decision: "approved" | "rejected" | "sent_back";
    decided_by: UserSummary;
    reason: string;
    created_at: string;
  }[];
  closed_reason: string;
  created_from: string | null;
  /** Why the reviewer asked for changes, while they are pending. */
  review_note: string;
  reviewed_at: string | null;
  reviewed_by: UserSummary | null;
  /** Why the submitter asked to edit it (or their note on a payment), while asked or granted. */
  edit_reason: string;
  /** What was asked once it was reviewed: an edit, or to add a payment. */
  edit_kind: "" | "edit" | "payment";
  /** Cash received below the selling price: why. */
  part_payment_reason: string;
  /** Payments added after submission, oldest first. */
  payments: RequestPayment[];
  /** Of the payment made at submission; null when nothing was paid then, or not cash. */
  payment_confirmation: PaymentCheck | null;
  /** A refund's own fields (null for anything else). */
  refund: RefundDetails | null;
  /** The transaction's refunds, newest first. */
  refunds: RefundSummary[];
  /** Optional. A credit request has its client's, copied when it was submitted. */
  relationship_manager: UserSummary | null;
  referrer: UserSummary | null;
  allowed: {
    approve: boolean;
    reject: boolean;
    cancel: boolean;
    /** The submitter, on the day it was submitted, once it went through. */
    void: boolean;
    copy: boolean;
    review: boolean;
    request_change: boolean;
    resubmit: boolean;
    /** The submitter, once it is reviewed. */
    request_edit: boolean;
    /** The head of Operations, while an edit is asked for. */
    decide_edit: boolean;
    /** The submitter, once it is reviewed and its payments confirmed, while something is still owed. */
    add_payment: boolean;
    /** Tourism Accounts, once it is reviewed, while a payment is not confirmed. */
    confirm_payment: boolean;
    /** Operations: start a refund of this transaction. */
    refund: boolean;
    /** Internal Control, on a refund after its first approval. */
    recommend: boolean;
    send_back: boolean;
    /** Tourism Accounts, on an approved refund transfer. */
    pay_out: boolean;
  };
};

export type RequestEvent = {
  id: string;
  action:
    | "submitted"
    | "sent_for_approval"
    /** The head of Operations reviewed it before the approvals and sent it on (comment in the note, 2026-12-18). */
    | "review_passed"
    | "first_approved"
    | "approved"
    | "rejected"
    | "completed"
    | "cancelled"
    | "reviewed"
    | "changes_requested"
    | "reopened"
    | "resubmitted"
    | "voided"
    /** The comment is the note. */
    | "commented"
    /** Edit after review: asked (reason in the note), granted, declined (reason in the note), made. */
    | "edit_requested"
    | "edit_granted"
    | "edit_declined"
    | "edited"
    /** Later payments: added (described in the note). Asked, granted and declined: only before 2026-12-21. */
    | "payment_requested"
    | "payment_granted"
    | "payment_declined"
    | "payment_added"
    /** Tourism Accounts: the payment (and why it was not received) in the note. */
    | "payment_confirmed"
    | "payment_not_received"
    /** Refunds: Internal Control recommended (comment in the note) or sent back (reason), and the transfer paid out. */
    | "recommended"
    | "sent_back"
    | "paid_out"
    /** On the refunded transaction: a refund of it asked for, and approved. */
    | "refund_requested"
    | "refund_approved";
  /** A resubmission's changes: [label, old, new] as text. */
  changes: [string, string, string][] | null;
  /** A comment marked urgent (emailed as well). */
  urgent?: boolean;
  actor: UserSummary | null;
  note: string;
  created_at: string;
};

/** What a request form sends. Amounts are text, as typed (commas removed). */
export type RequestPayload = {
  payment_type: PaymentType;
  party_type?: PartyType;
  client_id?: string | null;
  client_name?: string;
  /** Cash, for a client (not an affiliate): the cash client picked from the list. */
  cash_client_id?: string | null;
  /** Cash only: a credit request takes its client's. */
  relationship_manager_id?: number | null;
  referrer_id?: number | null;
  // Ticket
  passengers?: string[];
  airline?: string;
  pnr?: string;
  departure_date?: string;
  return_date?: string | null;
  route?: string;
  /** Instead of the route and dates, for a ticket of several flights. */
  flights?: Flight[];
  // Visa
  applicants?: string[];
  country?: string;
  visa_type?: string;
  // Hotel
  guests?: string[];
  check_in?: string;
  check_out?: string;
  hotel_name?: string;
  location?: string;
  room_type?: string;
  // Other service
  beneficiaries?: string[];
  service_type?: string;
  provider?: string;
  service_date?: string;
  duration?: string;
  // Travel package
  travellers?: string[];
  travel_start?: string;
  travel_end?: string | null;
  package_name?: string;
  primary_vendor?: string;
  components?: Array<Record<string, unknown>>;
  vendor?: string;
  published_fare?: string | null;
  net_commission?: string | null;
  commission_given?: string | null;
  selling_price?: string;
  cost_price?: string | null;
  /** Each person's prices, one per name: the request's prices are then their totals. */
  participant_prices?: PersonPricesPayload[];
  confirm_zero_revenue?: boolean;
  // Each section's amounts are typed in its currency ("" for Naira) at its rate.
  discount_currency?: string;
  discount_rate?: string | null;
  pricing_currency?: string;
  pricing_rate?: string | null;
  amount_paid?: string | null;
  /** Cash received below the selling price: why. */
  part_payment_reason?: string;
  /** ...and the day the client will pay the rest (YYYY-MM-DD, today or later). */
  pay_by?: string | null;
  payment_currency?: string;
  payment_rate?: string | null;
  evidence?: Evidence | null;
  /** Every payment evidence file (up to 5); the first is also `evidence`. */
  evidence_files?: Evidence[];
  created_from?: string | null;
  /** Check the form without saving it (done before the evidence is uploaded). */
  check_only?: boolean;
  /** Made once per form and sent with every attempt: a retry returns the request already made. */
  client_token?: string;
};

export async function fetchRequests(params: Record<string, string | number | boolean>) {
  const response = await apiClient.get<Paginated<ServiceRequestSummary>>("/service-requests", { params });
  return response.data;
}

export async function fetchRequest(id: string) {
  const response = await apiClient.get<ServiceRequestDetail>(`/service-requests/${id}`);
  return response.data;
}

export async function fetchRequestHistory(id: string, page = 1) {
  const response = await apiClient.get<Paginated<RequestEvent>>(`/service-requests/${id}/history`, { params: { page } });
  return response.data;
}

/** What waits for this person: requests to approve, and payments to confirm (Tourism Accounts). */
export async function fetchAwaitingCount() {
  const response = await apiClient.get<{ count: number; payments: number }>("/service-requests/awaiting-count");
  return response.data;
}

export async function submitRequest(service: ServiceKind, payload: RequestPayload) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${SERVICES[service].endpoint}`, payload);
  return response.data;
}

/** The check before submitting: {ok: true}, or the request itself when this form
 *  was already submitted (an earlier attempt's response was lost). */
export async function checkRequest(service: ServiceKind, payload: RequestPayload) {
  const response = await apiClient.post<{ ok: true } | ServiceRequestDetail>(
    `/service-requests/${SERVICES[service].endpoint}`,
    { ...payload, check_only: true },
  );
  return response.data;
}

/** Approve, or at the head of Operations' review send on for approval; `comment` is optional. */
export async function approveRequest(id: string, comment = "") {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/approve`, { comment });
  return response.data;
}

/** Back to the submitter for changes: from the head of Operations' review, an approval or Internal Control's check. */
export async function sendBackRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/send-back`, { reason });
  return response.data;
}

export async function rejectRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/reject`, { reason });
  return response.data;
}

export async function reviewRequest(id: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/review`, {});
  return response.data;
}

export async function requestChange(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/request-change`, { reason });
  return response.data;
}

/** The changed form after the reviewer asked for changes. */
export async function resubmitRequest(id: string, payload: RequestPayload) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/resubmit`, payload);
  return response.data;
}

export async function checkResubmit(id: string, payload: RequestPayload) {
  const response = await apiClient.post<{ ok: true }>(`/service-requests/${id}/resubmit`, { ...payload, check_only: true });
  return response.data;
}

export type ReviewDay = {
  day: string;
  total: number;
  awaiting: number;
  reviewed: number;
  changes_requested: number;
  /** Waiting for approval again after a change. */
  pending_approval: number;
  /** How many of the day's transactions this user can review now (for "Review all"). */
  can_review_all: number;
};

export async function fetchReviewDays(params: Record<string, string | number> = {}) {
  const response = await apiClient.get<Paginated<ReviewDay>>("/service-requests/review-days", { params });
  return response.data;
}

/** `count` is the number the reviewer confirmed; the API refuses if it has changed. */
export async function reviewDay(day: string, count: number) {
  const response = await apiClient.post<{ reviewed: number }>(`/service-requests/review-days/${day}/review`, { count });
  return response.data.reviewed;
}

/** The export holds at most this many days, a year (the API checks it too). */
export const EXPORT_MAX_DAYS = 366;

/** What is wrong with an export range, by field (empty when it is fine). Days are YYYY-MM-DD. */
export function checkExportRange(start: string, end: string, today: string): { start?: string; end?: string } {
  if (!start) return { start: "Choose the first day." };
  const last = end || start;
  if (last < start) return { end: "The last day cannot be before the first." };
  if (last > today) return { end: "The last day cannot be after today." };
  const days = Math.round((Date.parse(`${last}T00:00:00Z`) - Date.parse(`${start}T00:00:00Z`)) / 86_400_000) + 1;
  if (days > EXPORT_MAX_DAYS) return { end: "Export at most one year at a time." };
  return {};
}

/** The reviewed transactions (Daily review page), every request submitted in the days (Requests page), or a salesperson's own clients' requests. */
export type ExportScope = "reviewed" | "all" | "own";

const EXPORT_NAMES: Record<ExportScope, string> = {
  reviewed: "service-requests",
  all: "all-service-requests",
  own: "my-clients-requests",
};
const exportName = (scope: ExportScope) => EXPORT_NAMES[scope];
/** What the API is asked for: it works out by itself that a salesperson gets only their own clients. */
const askedScope = (scope: ExportScope) => (scope === "own" ? "all" : scope);

/** The export's file name, as the API names it (its header is not readable across origins). */
export function exportFileName(start: string, end: string, scope: ExportScope = "reviewed") {
  const last = end || start;
  return last === start ? `${exportName(scope)}-${start}.xlsx` : `${exportName(scope)}-${start}-to-${last}.xlsx`;
}

/** "All time" (2026-12-18): from the first day with anything to export, to `today`. */
export function allTimeFileName(today: string, scope: ExportScope = "reviewed") {
  return `${exportName(scope)}-all-time-to-${today}.xlsx`;
}

/**
 * The export of the days as an .xlsx file, and its name. Errors
 * come back as a Blob; they are read as JSON so the usual messages apply.
 */
export async function exportTransactions(start: string, end: string, allTime = false, scope: ExportScope = "reviewed") {
  try {
    const response = await apiClient.get<Blob>("/service-requests/export", {
      params: { ...(allTime ? { all_time: "true" } : { start, end: end || start }), scope: askedScope(scope) },
      responseType: "blob",
    });
    return { blob: response.data, name: allTime ? allTimeFileName(end, scope) : exportFileName(start, end, scope) };
  } catch (error) {
    throw await readBlobError(error);
  }
}

/** An error whose body came back as a Blob, with the body read as JSON when it is. */
async function readBlobError(error: unknown) {
  const response = (error as { response?: { data?: unknown } }).response;
  if (response?.data instanceof Blob) {
    try {
      response.data = JSON.parse(await response.data.text());
    } catch {
      // Not JSON: leave it for the generic message.
    }
  }
  return error;
}

// Choosing the export's sheets and fields, and named presets (2026-12-09).

export type ExportSheet = { key: string; label: string };

/** A column of the export; one field covers that column on every sheet that has it. */
export type ExportField = {
  key: string;
  label: string;
  /** Reference: always in the file. */
  always: boolean;
  /** The keys of the sheets that have this column. */
  sheets: string[];
};

export type ExportChoices = {
  sheets: ExportSheet[];
  groups: { label: string; fields: ExportField[] }[];
};

export type ExportPreset = {
  id: number;
  name: string;
  sheets: string[];
  fields: string[];
  created_by: UserSummary | null;
  /** Only whoever saved a preset renames, changes or deletes it. */
  can_change: boolean;
  created_at: string;
  updated_at: string;
};

export type ExportChoice = { sheets: string[]; fields: string[] };

export async function fetchExportChoices(scope: ExportScope = "reviewed") {
  const response = await apiClient.get<ExportChoices>("/service-requests/export/choices", { params: { scope: askedScope(scope) } });
  return response.data;
}

export async function fetchExportPresets() {
  const response = await apiClient.get<Paginated<ExportPreset>>("/service-requests/export/presets", {
    params: { page_size: 100 },
  });
  return response.data.results;
}

export async function createExportPreset(name: string, choice: ExportChoice) {
  const response = await apiClient.post<ExportPreset>("/service-requests/export/presets", { name, ...choice });
  return response.data;
}

export async function updateExportPreset(id: number, changes: Partial<ExportChoice & { name: string }>) {
  const response = await apiClient.patch<ExportPreset>(`/service-requests/export/presets/${id}`, changes);
  return response.data;
}

export async function deleteExportPreset(id: number) {
  await apiClient.delete(`/service-requests/export/presets/${id}`);
}

/** Every sheet and every field: what "All sheets and fields" exports. */
export function fullChoice(choices: ExportChoices): ExportChoice {
  return {
    sheets: choices.sheets.map((sheet) => sheet.key),
    fields: choices.groups.flatMap((group) => group.fields.map((field) => field.key)),
  };
}

/**
 * A saved preset as a choice this exporter can make: sheets or fields it no
 * longer has (or that were renamed since) are dropped.
 */
export function presetChoice(preset: ExportPreset, choices: ExportChoices): ExportChoice {
  const sheets = new Set(choices.sheets.map((sheet) => sheet.key));
  const fields = new Set(choices.groups.flatMap((group) => group.fields.map((field) => field.key)));
  return {
    sheets: preset.sheets.filter((key) => sheets.has(key)),
    fields: preset.fields.filter((key) => fields.has(key)),
  };
}

/** The groups of fields on at least one of the chosen sheets (Summary has none). */
export function fieldsOnSheets(choices: ExportChoices, sheets: string[]) {
  const chosen = new Set(sheets);
  return choices.groups
    .map((group) => ({ ...group, fields: group.fields.filter((field) => field.sheets.some((key) => chosen.has(key))) }))
    .filter((group) => group.fields.length > 0);
}

/** Whether two choices pick the same sheets and fields, whatever the order. */
export function sameChoice(a: ExportChoice, b: ExportChoice) {
  const same = (x: string[], y: string[]) => x.length === y.length && new Set([...x, ...y]).size === x.length;
  return same(a.sheets, b.sheets) && same(a.fields, b.fields);
}

/** The export with only the chosen sheets and fields (Reference is always kept). */
export async function exportChosen(
  start: string,
  end: string,
  choice: ExportChoice,
  allTime = false,
  scope: ExportScope = "reviewed",
) {
  try {
    const range = allTime ? { all_time: true } : { start, end: end || start };
    const response = await apiClient.post<Blob>(
      "/service-requests/export/custom",
      { ...range, scope: askedScope(scope), sheets: choice.sheets, fields: choice.fields },
      { responseType: "blob" },
    );
    return { blob: response.data, name: allTime ? allTimeFileName(end, scope) : exportFileName(start, end, scope) };
  } catch (error) {
    throw await readBlobError(error);
  }
}

export async function cancelRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/cancel`, { reason });
  return response.data;
}

export async function voidRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/void`, { reason });
  return response.data;
}

/** The submitter asks to edit a reviewed transaction. */
export async function requestEdit(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/request-edit`, { reason });
  return response.data;
}

export async function grantEdit(id: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/grant-edit`);
  return response.data;
}

export async function declineEdit(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/decline-edit`, { reason });
  return response.data;
}

/** A payment to check: `payment` is a later payment's id, null for the one made at submission. */
export type PaymentToCheck = { payment: string | null; amount: string };

/** The payments Tourism Accounts has not confirmed yet, oldest first. */
export function paymentsToCheck(request: ServiceRequestDetail) {
  const found: Array<PaymentToCheck & { currency: string; foreign_amount: string | null }> = [];
  if (request.payment_confirmation?.status === "waiting" && request.amount_paid !== null) {
    found.push({
      payment: null, amount: request.amount_paid, currency: request.payment_currency, foreign_amount: request.foreign_amount_paid,
    });
  }
  for (const item of request.payments) {
    if (item.confirmation.status === "waiting") {
      found.push({ payment: item.id, amount: item.amount, currency: item.currency, foreign_amount: item.foreign_amount });
    }
  }
  return found;
}

/** Tourism Accounts: the payment arrived. */
export async function confirmPayment(id: string, { payment, amount }: PaymentToCheck) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/confirm-payment`, { payment, amount });
  return response.data;
}

/** Tourism Accounts: it did not arrive, so it is owed again. */
export async function paymentNotReceived(id: string, { payment, amount }: PaymentToCheck, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/payment-not-received`, { payment, amount, reason });
  return response.data;
}

export type PaymentPayload = {
  /** As typed, in Naira or in `currency`. */
  amount: string;
  currency: string;
  rate: string | null;
  evidence: Evidence | null;
  evidence_files?: Evidence[];
  /** The new day the client will pay, when this payment still leaves something owed. */
  pay_by?: string | null;
  check_only?: boolean;
  /** One per payment form, so a retry after a lost response finds the payment it saved. */
  client_token?: string;
};

/** Checks a later payment without saving it (before its proof is uploaded). */
export async function checkPayment(id: string, payload: PaymentPayload) {
  const response = await apiClient.post<{ ok: true }>(`/service-requests/${id}/payments`, { ...payload, check_only: true });
  return response.data;
}

export async function addPayment(id: string, payload: PaymentPayload) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/payments`, payload);
  return response.data;
}

/** What a refund of the transaction starts from (Operations only); `editing` leaves out that refund's own amount. */
export async function fetchRefundInfo(id: string, editing?: string) {
  const params = editing ? { editing } : undefined;
  const response = await apiClient.get<RefundInfo>(`/service-requests/${id}/refund-info`, { params });
  return response.data;
}

/** Checks the refund form without saving it (before its files are uploaded). */
export async function checkRefund(payload: RefundPayload, editing?: string) {
  const path = editing ? `/service-requests/${editing}/resubmit` : "/service-requests/refunds";
  const response = await apiClient.post<{ ok: true } | ServiceRequestDetail>(path, { ...payload, check_only: true });
  return response.data;
}

/** A new refund, or (`editing`) the changes after Internal Control sent it back. */
export async function submitRefund(payload: RefundPayload, editing?: string) {
  const path = editing ? `/service-requests/${editing}/resubmit` : "/service-requests/refunds";
  const response = await apiClient.post<ServiceRequestDetail>(path, payload);
  return response.data;
}

/** Internal Control recommends the refund to the ED, with its comment. */
export async function recommendRefund(id: string, note: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/recommend`, { note });
  return response.data;
}

export async function sendBackRefund(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/send-back`, { reason });
  return response.data;
}

export async function checkPayout(id: string, files: Evidence[]) {
  const response = await apiClient.post<{ ok: true }>(`/service-requests/${id}/pay-out`, { ...proofFields(files), check_only: true });
  return response.data;
}

/** Tourism Accounts marks a refund transfer paid out, with the proof (up to 5 files). */
export async function payOutRefund(id: string, files: Evidence[]) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/pay-out`, proofFields(files));
  return response.data;
}

/** Comments go in the request's history. At most 2,000 characters. */
export const MAX_COMMENT = 2000;

/** An urgent comment is also emailed to everyone involved (group mailboxes for Internal Control, Accounts and Operations). */
export async function addComment(id: string, text: string, urgent = false) {
  const response = await apiClient.post<RequestEvent>(`/service-requests/${id}/comments`, { text, urgent });
  return response.data;
}

/** A short-lived link to the payment evidence, to a later payment's when `payment` is given,
 *  to a refund transfer's proof when it is "payout", or to a refund's client approval document
 *  when it is "approval". `file` picks one of several, from 1. */
export async function evidenceLink(id: string, payment?: string, file = 1) {
  const params = {
    ...(payment === "payout" ? { payout: "true" } : payment === "approval" ? { approval: "true" } : payment ? { payment } : {}),
    ...(file > 1 ? { file } : {}),
  };
  const response = await apiClient.get<{ url: string }>(`/service-requests/${id}/evidence`, { params });
  return response.data.url;
}

export type SuggestedField =
  | "airline"
  | "vendor"
  | "country"
  | "visa_type"
  | "hotel_name"
  | "location"
  | "service_type"
  | "provider";

export async function fetchSuggestions(service: ServiceKind, field: SuggestedField, search: string, page = 1) {
  const response = await apiClient.get<Paginated<string>>("/service-requests/suggestions", {
    params: { service, field, search, page },
  });
  return response.data;
}

/** Uploads the file straight to private storage and returns what the request records. */
export async function uploadEvidence(file: File): Promise<Evidence> {
  const contentType = file.type || "application/octet-stream";
  const { data } = await apiClient.post<{ upload_url: string; object_key: string; content_type: string }>(
    "/service-requests/evidence-upload-url",
    { file_name: file.name, content_type: contentType, size: file.size },
  );
  const uploaded = await fetch(data.upload_url, {
    method: "PUT",
    body: file,
    headers: { "Content-Type": data.content_type },
  });
  if (!uploaded.ok) throw new Error(`The upload failed (status ${uploaded.status}). Try again.`);
  return { object_key: data.object_key, file_name: file.name, content_type: data.content_type, size: file.size };
}

/** At most this many proof files per upload (2026-12-09), each up to EVIDENCE_MAX_BYTES. */
export const MAX_EVIDENCE_FILES = 5;

/**
 * A proof file on a form: one chosen now (`file`, uploaded only when the form
 * is sent) or one already kept (`kept`: from the request being changed, or the
 * one a copy starts from).
 */
export type ProofFile = { id: string; name: string; type: string; size: number; file: File | null; kept: Evidence | null };

let proofCount = 0;
const proofId = () => `proof-${(proofCount += 1)}`;

export function proofFromFile(file: File): ProofFile {
  return { id: proofId(), name: file.name, type: file.type, size: file.size, file, kept: null };
}

export function proofFromEvidence(evidence: Evidence): ProofFile {
  return {
    id: proofId(), name: evidence.file_name, type: evidence.content_type, size: evidence.size, file: null, kept: evidence,
  };
}

/** A request's kept files: every one, or its single `evidence` from before 2026-12-09. */
export function proofsOf(evidence: Evidence | null, files: Evidence[] | undefined): ProofFile[] {
  return (files?.length ? files : evidence ? [evidence] : []).map(proofFromEvidence);
}

/** The files as the check before uploading sees them: a new one is described, with no key. */
export function describeProofs(files: ProofFile[]): Evidence[] {
  return files.map(
    (item) => item.kept ?? { object_key: "", file_name: item.name, content_type: item.type || "application/octet-stream", size: item.size },
  );
}

/** Uploads the new files (one after another) and returns every file as the form sends it. */
export async function uploadProofs(files: ProofFile[], onUploaded?: (id: string, evidence: Evidence) => void): Promise<Evidence[]> {
  const result: Evidence[] = [];
  for (const item of files) {
    if (item.kept) {
      result.push(item.kept);
      continue;
    }
    const evidence = await uploadEvidence(item.file!);
    // Kept, so a retry does not upload it again.
    onUploaded?.(item.id, evidence);
    result.push(evidence);
  }
  return result;
}

/** The proof fields of a form: the first file as `evidence`, all of them as `evidence_files`. */
export function proofFields(files: Evidence[]): { evidence: Evidence | null; evidence_files?: Evidence[] } {
  return files.length ? { evidence: files[0], evidence_files: files } : { evidence: null };
}

/** Amounts as the API wants them: commas removed, empty as null. */
export function amountOrNull(value: string): string | null {
  const text = value.replace(/,/g, "").trim();
  return text ? text : null;
}

export function parseAmount(value: string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const text = String(value).replace(/,/g, "").trim();
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}

/** The last rate to Naira used for each foreign currency (a transaction or a later payment). */
export type LastRates = Record<string, { rate: string; at: string }>;

let lastRatesRequest: Promise<LastRates> | null = null;

/**
 * The last rates, fetched once per page load (an error gives none, so the
 * forms never block on it).
 */
export function fetchLastRates(): Promise<LastRates> {
  lastRatesRequest ??= apiClient
    .get<{ rates: LastRates }>("/service-requests/last-rates")
    .then((response) => response.data.rates)
    .catch(() => {
      lastRatesRequest = null;
      return {};
    });
  return lastRatesRequest;
}

/** How far from the last rate a typed rate may be before the form warns. */
export const RATE_WARNING_SPREAD = 0.25;

/**
 * A soft warning when a typed rate is far from the last rate used for that
 * currency (a typo such as 15,000 for 1,500 multiplies every Naira figure).
 * Never blocks; "" when the rate looks right or there is nothing to compare.
 */
export function rateWarning(currency: string, typed: string, rates: LastRates): string {
  const last = currency ? rates[currency] : undefined;
  const value = Number(typed.replace(/,/g, ""));
  const previous = last ? Number(last.rate) : NaN;
  if (!last || !typed.trim() || !Number.isFinite(value) || value <= 0 || !Number.isFinite(previous) || previous <= 0) {
    return "";
  }
  if (Math.abs(value - previous) / previous <= RATE_WARNING_SPREAD) return "";
  const shown = previous.toLocaleString("en-NG", { maximumFractionDigits: 6 });
  const day = new Date(last.at).toLocaleDateString("en-NG", { day: "numeric", month: "short", year: "numeric" });
  return `The last ${currency} rate used was ₦${shown} (${day}). Check this rate before you go on.`;
}

/** "18 Dec 2026": the day the client said it would pay the rest. */
export function formatPayBy(date: string) {
  return new Date(`${date}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

/** Today in Lagos (YYYY-MM-DD), the day the server counts in. */
export function lagosToday() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Lagos" }).format(new Date());
}

/**
 * Where a cash part payment stands against the day the client said it would pay (2026-12-18):
 * "overdue" (still owed, past it), "due" (today), "later", or null (nothing owed or no date).
 */
export function payByState(request: Pick<ServiceRequestSummary, "pay_by" | "payment_status" | "status">) {
  const owing = request.payment_status === "not_paid" || request.payment_status === "partially_paid";
  if (!request.pay_by || !owing || request.status === "cancelled" || request.status === "rejected" || request.status === "voided")
    return null;
  const today = lagosToday();
  return request.pay_by < today ? "overdue" : request.pay_by === today ? "due" : "later";
}
